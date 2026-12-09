"""宿主内置工具的装配。保留原有的按需加载，不在单纯列出工具时初始化模型依赖。"""
from actions.public_tools import install_public_factories


def _write(options):
    from actions.write_file import WriteFileAction
    return WriteFileAction(allowed_exts=options.allowed_exts, write_mode=options.write_mode)


def _read(_options):
    from actions.read_repo_file import ReadRepoFileAction
    return ReadRepoFileAction()


def _shell(_options):
    from actions.chat.shell_exec import ShellAction
    return ShellAction()


def _image(options):
    from actions.gen_image import GenImageAction
    return GenImageAction(subdir=options.subdir)


def install_builtin_tools():
    install_public_factories({"write_file": _write, "read_file": _read, "shell": _shell, "gen_image": _image})
