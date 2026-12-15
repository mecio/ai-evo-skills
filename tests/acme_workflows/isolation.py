"""Linux network prohibition inherited by every scenario subprocess (no fallback)."""
import ctypes
import errno
import sys


def deny_network():
    if sys.platform != 'linux':
        raise RuntimeError('Offline workflow tests require Linux and libseccomp.so.2')
    lib = ctypes.CDLL('libseccomp.so.2', use_errno=True)
    lib.seccomp_init.argtypes = [ctypes.c_uint32]
    lib.seccomp_init.restype = ctypes.c_void_p
    lib.seccomp_syscall_resolve_name.argtypes = [ctypes.c_char_p]
    lib.seccomp_syscall_resolve_name.restype = ctypes.c_int
    lib.seccomp_rule_add.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int, ctypes.c_uint]
    lib.seccomp_rule_add.restype = ctypes.c_int
    lib.seccomp_load.argtypes = [ctypes.c_void_p]
    lib.seccomp_load.restype = ctypes.c_int
    lib.seccomp_release.argtypes = [ctypes.c_void_p]
    context = lib.seccomp_init(0x7fff0000)  # SCMP_ACT_ALLOW
    if not context:
        raise RuntimeError('Cannot allocate network filter')
    try:
        for name in ('socket', 'connect', 'sendto', 'sendmsg', 'sendmmsg', 'io_uring_setup'):
            number = lib.seccomp_syscall_resolve_name(name.encode())
            if number < 0 or lib.seccomp_rule_add(context, 0x00050000 | errno.EPERM, number, 0):
                raise RuntimeError('Cannot deny network syscall: ' + name)
        # libseccomp sets no_new_privs; the filter persists through fork/exec.
        if lib.seccomp_load(context):
            raise RuntimeError('Cannot enforce network filter; no scenario was executed')
    finally:
        lib.seccomp_release(context)
