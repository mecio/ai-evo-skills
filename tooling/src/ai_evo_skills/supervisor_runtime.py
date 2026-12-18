"""Durable host-owned coordinator loop; project policy and semantic AI are callbacks."""
from __future__ import annotations
import fcntl
import hashlib
import json
import os
from pathlib import Path
import subprocess
import uuid
from .conversation_store import _write_json
from .output_contract import strict_json, prepare_result, persist_result
from .conversation_oracle import validate_transition, validate_transition_proposal


def bind_assessment(view, value):
    """Attach host-verified review identifiers to a semantic AI assessment."""
    if not isinstance(value, dict):
        raise ValueError('invalid semantic supervisor assessment')
    bindings={'snapshot_id':view['snapshot_id'],
              'reviewed_evidence_ids':[item['id'] for item in view['evidence']]}
    for key, expected in bindings.items():
        if key in value and value[key] != expected:
            raise ValueError(f'assessment {key} differs from the verified snapshot')
    return {**value, **bindings}


class SupervisorLoop:
    def __init__(self, directory, request, adapter, project, assess, execute, recover, daily, oracle=None):
        self.directory=Path(directory);self.request=request;self.adapter=adapter
        self.project=project;self.assess=assess;self.execute=execute;self.recover=recover;self.daily=daily;self.oracle=oracle
        self.path=self.directory/'state.json'

    def save(self):
        _write_json(self.path,self.state)

    def move(self,phase,**values):
        self.state.update(values);self.state['phase']=phase;self.save()

    def payload(self,**values):
        return {'request':self.state['request'],'context':self.state['context'],'runtime_id':self.state['runtime_id'],**values}

    def close_error(self,reason):
        if 'closure' in self.state:
            return self.project('finish',self.payload(summary=self.state['closure']['summary'],daily=None,reason=reason))
        return self.project('abort',self.payload(reason=reason))

    def run(self):
        self.directory.mkdir(mode=0o700,parents=True,exist_ok=True)
        if self.directory.is_symlink() or self.path.is_symlink():raise ValueError('unsafe supervisor journal')
        fd=os.open(self.directory/'runtime.lock',os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
        try:
            fcntl.flock(fd,fcntl.LOCK_EX)
            binding=hashlib.sha256(json.dumps({'request':self.request,'adapter':self.adapter},sort_keys=True).encode()).hexdigest()
            if self.path.exists():
                self.state=strict_json(self.path.read_text())
                if self.state['binding']!=binding:raise ValueError('supervisor journal belongs to another request or adapter')
            else:
                request=dict(self.request)
                if not request.get('turn_id'):request['turn_id']=uuid.uuid4().hex
                self.state={'schema_version':1,'binding':binding,'runtime_id':uuid.uuid4().hex,'request':request,'phase':'start','index':0}
                self.save()
            try:
                while self.state['phase']!='done':self.advance()
            except (ValueError,OSError,RuntimeError,subprocess.SubprocessError) as exc:
                if 'context' not in self.state:raise
                result=self.close_error('supervisor-runtime-stopped: '+str(exc))
                self.move('done',result=result)
            return self.state['result']
        finally:os.close(fd)

    def advance(self):
        s=self.state;phase=s['phase']
        if phase=='start':
            value=self.project('start',{'request':s['request'],'runtime_id':s['runtime_id']})
            if (not isinstance(value.get('context'),dict) or type(value.get('max_transitions')) is not int
                    or not 1<=value['max_transitions']<=1000):raise ValueError('invalid project supervisor start')
            if 'recovery' in value:
                self.move('resume', context=value['context'], limit=value['max_transitions'], recovery=value['recovery'], recipe_inflight=False)
            elif 'result' in value:
                if not isinstance(value['result'], dict):raise ValueError('invalid project start result')
                self.move('done',context=value['context'],limit=value['max_transitions'],result=value['result'])
            else:
                self.move('inspect',context=value['context'],limit=value['max_transitions'])
        elif phase=='resume':
            if s.get('recipe_inflight'):
                raise RuntimeError('journal recovery was interrupted; preserve recovered artifacts for reconciliation')
            checked = self.project('resume-verify', self.payload(recovery=s['recovery']))
            if checked.get('ready') is not True: raise ValueError('recovery evidence no longer valid')
            self.move('resume', recipe_inflight=True)
            execution = self.execute(s['recovery'], self.directory/'host-recipe-000')
            self.move('resume-outcome', execution=execution)
        elif phase=='resume-outcome':
            result = self.project('resume-outcome', self.payload(recovery=s['recovery'], execution=s['execution']))
            self.move('done', result=result)
        elif phase=='inspect':
            if s['index']>=s['limit']:
                self.move('done',result=self.close_error('transition-limit-reached'));return
            view=self.project('inspect',self.payload())
            self.move('oracle' if self.oracle is not None else 'assess',view=view)
        elif phase=='oracle':
            route=self.oracle(s['view'],self.directory/f"oracle-{s['index']:03d}")
            validate_transition(route,s['view'])
            self.move('assess',oracle=route)
        elif phase=='assess':
            assessment=(self.assess(s['view'],s['oracle'],self.directory/f"assessment-{s['index']:03d}")
                        if self.oracle is not None else
                        self.assess(s['view'],self.directory/f"assessment-{s['index']:03d}"))
            self.move('prepare',assessment=assessment)
        elif phase=='prepare':
            prepared=self.project('prepare',self.payload(assessment=s['assessment'],inspection=s['view']))
            decision=prepared.get('decision');receipt=prepared.get('receipt',{})
            if (not isinstance(decision,dict) or receipt.get('event',{}).get('decision')!=decision
                    or str(decision.get('issue'))!=str(s['request']['issue'])
                    or decision.get('profile')!=s['request']['profile']
                    or receipt.get('event',{}).get('assignment_id')!=s['context']['assignment_id']):
                raise ValueError('prepared decision has no matching bound receipt')
            if prepared.get('result') is not None:self.move('done',result=prepared['result']);return
            if decision['action']=='finalize':self.move('finalize',prepared=prepared);return
            if decision['action']!='execute-recipe':raise ValueError('project returned no result for a terminal decision')
            if not isinstance(decision.get('recipe'),str) or not isinstance(decision.get('inputs'),dict):raise ValueError('invalid executable decision')
            if self.oracle is not None and decision['recipe'] not in s['oracle']['allowed_recipes']:
                raise ValueError('oracle did not authorize this recipe transition')
            self.move('execute',prepared=prepared,recipe_inflight=False)
        elif phase=='execute':
            decision=s['prepared']['decision'];directory=self.directory/f"host-recipe-{s['index']:03d}"
            if s.get('recipe_inflight'):
                execution=self.recover(decision,directory)
                if execution is None:raise RuntimeError('recipe-execute-result-unavailable; reconcile existing checkpoints and effects, never repeat automatically')
            else:
                checked=self.project('verify',self.payload(prepared=s['prepared'],inspection=s['view']))
                if checked.get('ready') is not True:raise ValueError('prepared recipe is no longer ready')
                s['recipe_inflight']=True;self.save()
                execution=self.execute(decision,directory)
            self.move('outcome',execution=execution)
        elif phase=='outcome':
            value=self.project('outcome',self.payload(prepared=s['prepared'],execution=s['execution']))
            if value.get('result') is not None:self.move('done',result=value['result']);return
            request=value.get('request',s['request'])
            if any(request.get(k)!=s['request'].get(k) for k in ('issue','profile','owner','turn_id')):raise ValueError('outcome changed supervisor identity')
            self.move('inspect',request=request,index=s['index']+1)
        elif phase=='finalize':
            closure=self.project('finalize',self.payload())
            self.move('daily' if closure['daily_required'] else 'finish',closure=closure,daily_inflight=False,daily_result=None,daily_reason='')
        elif phase=='daily':
            if s.get('daily_inflight'):
                self.move('finish',daily_result=None,daily_reason='Daily report outcome unavailable; workflow completion preserved.');return
            s['daily_inflight']=True;self.save()
            try:
                result=self.daily(s['closure']['daily_inputs'],self.directory/'daily')
                self.move('finish',daily_result=result)
            except (ValueError,OSError,RuntimeError,subprocess.SubprocessError) as exc:
                self.move('finish',daily_result=None,daily_reason=str(exc))
        elif phase=='finish':
            result=self.project('finish',self.payload(summary=s['closure']['summary'],daily=s.get('daily_result'),reason=s.get('daily_reason','')))
            self.move('done',result=result)
        else:raise ValueError('unknown supervisor runtime phase')


def mapped(context):
    roles=context.skill_roles or {};scripts=context.script_roles or {}
    required=('supervisor_workflow','supervisor_assessment','supervisor_daily_report')
    for role in required:
        name=roles.get(role);skill=context.registry.get(name)
        if skill is None or skill.kind!='command':raise ValueError('missing or invalid supervisor skill role: '+role)
    if len({roles[k] for k in required})!=len(required):raise ValueError('supervisor roles must identify distinct commands')
    policy=context.registry[roles['supervisor_assessment']].execution_policy
    if policy.get('workspace')!='read-only' or policy.get('network')!='disabled' or policy.get('capabilities'):
        raise ValueError('semantic supervisor assessment must be read-only without capabilities')
    oracle_name=roles.get('supervisor_oracle')
    if oracle_name is not None:
        if oracle_name in {roles[role] for role in required}:
            raise ValueError('supervisor oracle must use a distinct catalog command')
        oracle_skill=context.registry.get(oracle_name)
        oracle_policy=oracle_skill.execution_policy if oracle_skill is not None else {}
        if (oracle_skill is None or oracle_skill.kind!='command'
                or oracle_policy.get('workspace')!='read-only'
                or oracle_policy.get('network')!='disabled'
                or oracle_policy.get('capabilities')):
            raise ValueError('supervisor oracle must be a read-only offline command')
    name=scripts.get('supervisor_lifecycle')
    if not isinstance(name,str) or Path(name).name!=name:raise ValueError('missing supervisor lifecycle script role')
    path=context.project/'scripts'/name
    if path.is_symlink() or not path.is_file() or not os.access(path,os.X_OK):raise ValueError('invalid supervisor lifecycle script')
    return roles,path


def execute_host(context,step,*,artifacts_dir,timeout):
    from .input_contract import normalize_inputs
    from .conversation_skill_runner import _call,_execute_step,execute_resolved_recipe
    roles,script=mapped(context);skill=context.registry[roles['supervisor_workflow']]
    app=step['application'];name=step.get('uses') or step.get('command')
    if (name!=skill.name or Path(step['skill_path']).resolve()!=skill.path.resolve()
            or Path(app['working_directory']).resolve()!=context.repo.resolve()
            or app.get('execution_policy')!=skill.execution_policy
            or app['output_contract']['schema']!=skill.output_schema):raise ValueError('supervisor plan differs from current catalog')
    profile=context.profiles.get(app['profile']['profile'])
    if profile is None or (skill.execution_policy['network']=='enabled' and profile['resources']['network']=='disabled'):
        raise ValueError('supervisor network requirement blocked by execution profile')
    request=normalize_inputs(skill.input_contract,step['with']);adapter=app['executor']
    if adapter not in context.adapters:raise ValueError('unknown supervisor adapter')
    artifacts=Path(artifacts_dir);artifacts.mkdir(mode=0o700,parents=True,exist_ok=True)
    def project(operation,value):
        result=subprocess.run([str(script),operation],input=json.dumps(value,ensure_ascii=False),cwd=context.repo,
                              capture_output=True,text=True,timeout=min(timeout,300),check=False)
        if result.returncode:raise RuntimeError('project supervisor '+operation+' failed: '+result.stderr.strip()[-1000:])
        value=strict_json(result.stdout)
        if not isinstance(value,dict):raise ValueError('project supervisor must return an object')
        return value
    def ai_command(name,inputs,directory):
        wire={k:v if isinstance(v,str) else json.dumps(v,ensure_ascii=False) for k,v in inputs.items()}
        plan=strict_json(_call(('runtime','command','plan',name,'--adapter',adapter,'--conversation-origin','--inputs-json-stdin'),supplied=wire))
        from .conversation_presentation import attach_presentation
        presentation = app.get('conversation_presentation', {})
        if presentation:
            attach_presentation(plan, presentation.get('response_language'), presentation.get('output_adapter'))
        directory.mkdir(mode=0o700,parents=True,exist_ok=True);_write_json(directory/'plan.json',plan)
        return strict_json(_execute_step(plan,directory,1,timeout))
    def execution(decision,directory):
        target=context.registry.get(decision['recipe'])
        if target is None or target.kind!='recipe':raise ValueError('decision names an unknown recipe')
        directory.mkdir(mode=0o700,parents=True,exist_ok=True)
        _write_json(directory/'decision.json',decision)
        raw=execute_resolved_recipe(decision['recipe'],adapter,decision['inputs'],directory,timeout,
                                    **({'recovery': decision['recovery'], 'verify_recovery': lambda: project('resume-verify', loop.payload(recovery=decision))}
                                       if 'recovery' in decision else {}))
        try:output=strict_json(raw)
        except ValueError:output=raw
        status='paused' if isinstance(output,dict) and output.get('status')=='paused' else 'complete'
        return {'status':status,'output':output,'artifacts':str(directory)}
    def recover(decision,directory):
        # Re-evaluate only durable runtime results. Never execute a ready step during recovery.
        try:
            if strict_json((directory/'decision.json').read_text())!=decision:return None
            plan=strict_json((directory/'plan.json').read_text());results=strict_json((directory/'results.json').read_text())['results']
            if plan.get('recipe')!=decision['recipe']:return None
            transition=strict_json(_call(('runtime','recipe','advance'),supplied={'plan':plan,'results':results}))
            if transition.get('status')!='complete':return None
            return {'status':'complete','output':transition['output'],'artifacts':str(directory)}
        except (OSError,ValueError,RuntimeError):return None
    def oracle(view,directory):
        route=project('oracle', {'request':loop.state['request'],
                                 'context':loop.state['context'],
                                 'runtime_id':loop.state['runtime_id'], 'inspection':view})
        validate_transition(route,view)
        if any(context.registry.get(name) is None or context.registry[name].kind!='recipe'
               for name in route['candidates']):
            raise ValueError('oracle candidate is not a catalog recipe')
        if route['mapping']!='unmapped':
            return route
        if 'supervisor_oracle' not in roles:
            raise ValueError('unmapped transition requires a configured oracle AI command')
        proposal=ai_command(roles['supervisor_oracle'],
                            {'snapshot':view,'candidates':route['candidates']},directory/'ai')
        validate_transition_proposal(proposal,route,view)
        return {**route,'mapping':'ai-proposal',
                'allowed_recipes':[proposal['recipe']] if proposal['recipe'] else [],
                'reason_code':proposal['reason_code']}
    if 'supervisor_oracle' in roles:
        assessor=lambda view,route,path:bind_assessment(view,ai_command(
            roles['supervisor_assessment'],{'snapshot':view,'oracle':route},path))
    else:
        assessor=lambda view,path:ai_command(
            roles['supervisor_assessment'],{'snapshot':view},path)
    loop=SupervisorLoop(artifacts/'supervisor-runtime',request,adapter,project,
        assessor,execution,recover,
        lambda inputs,path:ai_command(roles['supervisor_daily_report'],inputs,path),
        oracle=oracle if 'supervisor_oracle' in roles else None)
    output=loop.run();result=prepare_result(json.dumps(output,ensure_ascii=False,sort_keys=True).encode(),app['output_contract'],compiled=True)
    persist_result(artifacts,result)
    (artifacts/'native.stdout').write_text(result['json'],encoding='utf-8')
    _write_json(artifacts/'diagnostic.json',{'source':'supervisor-runtime','native_exit_code':0,'exit_code':3 if result['paused'] else 0,'code':'command-paused' if result['paused'] else 'completed'})
    return result
