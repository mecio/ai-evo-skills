"""Internal scenario process. Install network protection before importing tests."""
import json
from pathlib import Path
import subprocess
import sys
import traceback
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.acme_workflows.isolation import deny_network


class Result(unittest.TextTestResult):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.cases = []

    def record(self, test, status, detail=''):
        self.cases.append({'id': test.id(), 'status': status, 'detail': detail[-8000:]})

    def addSuccess(self, test):
        super().addSuccess(test); self.record(test, 'passed')

    def addFailure(self, test, err):
        super().addFailure(test, err); self.record(test, 'failed', self._exc_info_to_string(err, test))

    def addError(self, test, err):
        super().addError(test, err); self.record(test, 'error', self._exc_info_to_string(err, test))

    def addSkip(self, test, reason):
        super().addSkip(test, reason); self.record(test, 'skipped', reason)

    def addExpectedFailure(self, test, err):
        super().addExpectedFailure(test, err); self.record(test, 'failed', 'Expected failures do not satisfy workflow acceptance')

    def addUnexpectedSuccess(self, test):
        super().addUnexpectedSuccess(test); self.record(test, 'failed', 'Unexpected success')

    def addSubTest(self, test, subtest, err):
        super().addSubTest(test, subtest, err)
        if err is not None:
            self.record(subtest, 'failed', self._exc_info_to_string(err, test))


def main():
    scenario_id, result_name, proof_name, scenario_name = sys.argv[1:]
    payload = {'status': 'error', 'test_count': 0, 'cases': [], 'error': ''}
    try:
        deny_network()
        # Verify the filter in a fresh interpreter, without Python hooks/sitecustomize.
        probe = '''import errno,socket,sys
for family in (socket.AF_INET,socket.AF_INET6):
 try:socket.socket(family,socket.SOCK_STREAM)
 except OSError as exc:
  if exc.errno!=errno.EPERM:sys.exit(2)
 else:sys.exit(3)
'''
        subprocess.run([sys.executable, '-I', '-S', '-c', probe], check=True, timeout=10)
        Path(proof_name).write_text(json.dumps({'network': 'denied', 'mechanism': 'linux-seccomp', 'exec_probe': 'passed'})+'\n')
        scenario = json.loads(Path(scenario_name).read_text())
        if scenario['id'] != scenario_id:
            raise ValueError('Scenario snapshot belongs to another selection')
        suite = unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromName(name) for name in scenario['tests'])
        result = unittest.TextTestRunner(verbosity=2, resultclass=Result).run(suite)
        passed = result.testsRun > 0 and result.wasSuccessful() and not result.skipped and not result.expectedFailures
        payload.update(status='passed' if passed else 'failed', test_count=result.testsRun, cases=result.cases)
    except Exception:
        payload['error'] = traceback.format_exc()[-8000:]
        print(payload['error'], file=sys.stderr)
    Path(result_name).write_text(json.dumps(payload, ensure_ascii=False, indent=2)+'\n')
    return 0 if payload['status'] == 'passed' else 1


if __name__ == '__main__':
    raise SystemExit(main())
