"""Knows which commands are heavy and roughly what they need.

The numbers are only a first guess. Once a job has finished successfully, its
measured usage replaces them. To teach stopcrashing a new tool, add it here.
"""

import os
import re
import shlex
from dataclasses import dataclass
from typing import Callable, List, Optional

ALL = 0.0  # "every core the machine has"


@dataclass(frozen=True)
class Workload:
    name: str
    mem_gb: float
    cores: float
    gpu: bool = False
    app: str = ""  # set when the command opens a desktop app rather than running a job


@dataclass(frozen=True)
class Heavy:
    workload: Workload
    command: str


Args = List[str]


def _has(args: Args, *wanted: str) -> bool:
    return any(a in wanted for a in args)


def _first_word(args: Args) -> str:
    return next((a for a in args if not a.startswith("-") and "=" not in a), "")


def _ffmpeg(args: Args) -> Optional[Workload]:
    text = " ".join(args)
    if "-i" not in args:
        return None
    if re.search(r"-(frames:v|vframes) 1\b", text) or re.search(r"-(c|codec) copy\b", text):
        return None  # grabbing a still, or copying streams without encoding
    if "-vn" in args:
        return None  # audio only
    if re.search(r"_(videotoolbox|nvenc|qsv|vaapi|amf)\b", text):
        return Workload("ffmpeg (hardware encoder)", 1.0, 3)
    return Workload("ffmpeg", 2.0, ALL)


def _blender(args: Args) -> Optional[Workload]:
    if _has(args, "--version", "-v", "--help", "-h"):
        return None
    if not _has(args, "-b", "--background"):
        return Workload("Blender", 4.0, 2, gpu=True, app="Blender")
    device = args[args.index("--cycles-device") + 1:][:1] if "--cycles-device" in args else []
    if device == ["CPU"]:
        return Workload("Blender render (CPU)", 5.0, ALL)
    return Workload("Blender render", 5.0, 4, gpu=True)


def _xcodebuild(args: Args) -> Optional[Workload]:
    if _has(args, "-version", "-list", "-showsdks", "-showBuildSettings", "-showdestinations", "-help", "clean"):
        return None
    return Workload("xcodebuild", 4.0, ALL)


def _subcommands(name: str, mem: float, *subs: str) -> Callable[[Args], Optional[Workload]]:
    def match(args: Args) -> Optional[Workload]:
        return Workload(name, mem, ALL) if _first_word(args) in subs else None
    return match


def _make(args: Args) -> Optional[Workload]:
    if _has(args, "-n", "--dry-run", "--version", "--help"):
        return None
    if _first_word(args) in ("clean", "help", "install", "format", "fmt", "lint", "distclean"):
        return None
    return Workload("make", 3.0, ALL)


def _cmake(args: Args) -> Optional[Workload]:
    return Workload("cmake build", 3.0, ALL) if "--build" in args else None


def _gradle(args: Args) -> Optional[Workload]:
    if _has(args, "--version", "-v", "--stop", "--status", "--help", "tasks", "projects", "dependencies"):
        return None
    return Workload("Gradle", 4.0, ALL)


def _docker(args: Args) -> Optional[Workload]:
    words = [a for a in args if not a.startswith("-")]
    if words[:1] == ["build"] or words[:2] in (["buildx", "build"], ["buildx", "bake"], ["image", "build"]):
        return Workload("docker build", 3.0, 4)
    if words[:1] == ["compose"] and ("build" in words or "--build" in args):
        return Workload("docker build", 3.0, 4)
    return None


def _package_script(args: Args) -> Optional[Workload]:
    words = [a for a in args if not a.startswith("-")]
    if words[:1] in (["run"], ["run-script"]):
        words = words[1:]
    elif words[:1] in (["exec"], ["dlx"], ["x"]):
        return match_argv(words[1:])
    script = words[0] if words else ""
    if re.search(r"(^|[:_-])(build|test|tests|e2e|bundle|dist|package|render|export|typecheck)($|[:_-])", script):
        return Workload("package script", 2.5, ALL)
    return None


def _npx(args: Args) -> Optional[Workload]:
    while args and args[0].startswith("-"):
        args = args[2:] if args[0] in ("-p", "--package") else args[1:]
    return match_argv(args)


def _pytest(args: Args) -> Optional[Workload]:
    # Plain pytest is one process. With xdist it starts one per core.
    parallel = any(re.match(r"-n(\d|auto|logical|$)|--numprocesses", a) for a in args)
    return Workload("pytest (parallel)", 2.5, ALL) if parallel else None


def _python(args: Args) -> Optional[Workload]:
    if "-m" in args:
        rest = args[args.index("-m") + 1:]
        return match_argv(rest) if rest else None
    return None


def _ollama(args: Args) -> Optional[Workload]:
    return Workload("local model", 6.0, 2, gpu=True) if _first_word(args) in ("run", "serve") else None


def _unity(args: Args) -> Optional[Workload]:
    if any(a.lower() == "-batchmode" for a in args):
        return Workload("Unity build", 6.0, ALL)
    return Workload("Unity", 5.0, 3, gpu=True, app="Unity")


def _godot(args: Args) -> Optional[Workload]:
    return Workload("Godot export", 2.0, 4) if any(a.startswith("--export") for a in args) else None


def _simctl(args: Args) -> Optional[Workload]:
    return Workload("iOS Simulator", 3.0, 2, app="Simulator") if args[:1] == ["boot"] else None


DESKTOP_APPS = {
    "robloxstudio": Workload("Roblox Studio", 4.0, 2, gpu=True, app="RobloxStudio"),
    "roblox studio": Workload("Roblox Studio", 4.0, 2, gpu=True, app="RobloxStudio"),
    "blender": Workload("Blender", 4.0, 2, gpu=True, app="Blender"),
    "unity": Workload("Unity", 5.0, 3, gpu=True, app="Unity"),
    "unity hub": Workload("Unity", 5.0, 3, gpu=True, app="Unity"),
    "unrealeditor": Workload("Unreal Editor", 10.0, 4, gpu=True, app="UnrealEditor"),
    "xcode": Workload("Xcode", 3.0, 2, app="Xcode"),
    "android studio": Workload("Android Studio", 4.0, 2, app="Android Studio"),
    "simulator": Workload("iOS Simulator", 3.0, 2, app="Simulator"),
    "docker": Workload("Docker Desktop", 4.0, 2, app="Docker"),
    "final cut pro": Workload("Final Cut Pro", 5.0, 3, gpu=True, app="Final Cut Pro"),
    "davinci resolve": Workload("DaVinci Resolve", 6.0, 3, gpu=True, app="DaVinci Resolve"),
}


def _open(args: Args) -> Optional[Workload]:
    for i, arg in enumerate(args):
        if arg == "-a" and i + 1 < len(args):
            target = args[i + 1]
        elif arg.endswith(".app") or arg.endswith(".app/"):
            target = arg
        else:
            continue
        name = os.path.basename(target.rstrip("/"))
        return DESKTOP_APPS.get(re.sub(r"\.app$", "", name).lower())
    return None


def _always(name: str, mem: float, cores: float, gpu: bool = False) -> Callable[[Args], Optional[Workload]]:
    def match(args: Args) -> Optional[Workload]:
        return None if _has(args, "--version", "--help", "-h", "-V") else Workload(name, mem, cores, gpu)
    return match


PROGRAMS = {
    # Video, 3D and games
    "ffmpeg": _ffmpeg,
    "handbrakecli": _always("HandBrake", 2.0, ALL),
    "aerender": _always("After Effects render", 8.0, ALL, True),
    "remotion": _subcommands("Remotion render", 4.0, "render", "bundle", "benchmark"),
    "blender": _blender,
    "unity": _unity,
    "unrealeditor": _always("Unreal Editor", 10.0, ALL, True),
    "unrealeditor-cmd": _always("Unreal build", 10.0, ALL),
    "runuat.sh": _always("Unreal build", 10.0, ALL),
    "godot": _godot,
    # Native builds
    "xcodebuild": _xcodebuild,
    "swift": _subcommands("Swift build", 3.0, "build", "test", "run"),
    "cargo": _subcommands("cargo", 3.0, "build", "b", "test", "t", "run", "r", "check", "c", "clippy", "bench", "install", "nextest", "doc"),
    "go": _subcommands("go build", 2.0, "build", "test", "install"),
    "make": _make,
    "gmake": _make,
    "ninja": _make,
    "cmake": _cmake,
    "bazel": _subcommands("Bazel", 4.0, "build", "test", "run"),
    "gradle": _gradle,
    "gradlew": _gradle,
    "mvn": _always("Maven", 3.0, ALL),
    "dotnet": _subcommands("dotnet build", 3.0, "build", "test", "publish"),
    "flutter": _subcommands("Flutter build", 4.0, "build", "run", "test"),
    "fastlane": _always("fastlane", 4.0, ALL),
    "docker": _docker,
    # Web
    "npm": _package_script,
    "pnpm": _package_script,
    "yarn": _package_script,
    "bun": _package_script,
    "npx": _npx,
    "bunx": _npx,
    "next": _subcommands("Next.js build", 3.0, "build"),
    "vite": _subcommands("Vite build", 2.0, "build"),
    "webpack": _always("webpack", 2.0, 2),
    "turbo": _always("Turborepo", 4.0, ALL),
    "nx": _always("Nx", 4.0, ALL),
    "tsc": _always("tsc", 1.5, 2),
    "jest": _always("Jest", 3.0, ALL),
    "vitest": _always("Vitest", 3.0, ALL),
    "playwright": _subcommands("Playwright", 3.0, "test"),
    "cypress": _subcommands("Cypress", 3.0, "run"),
    "electron-builder": _always("electron-builder", 2.0, ALL),
    "expo": _subcommands("Expo build", 4.0, "run:ios", "run:android", "export"),
    "eas": _subcommands("EAS build", 4.0, "build"),
    # Python and models
    "pytest": _pytest,
    "uv": lambda args: match_argv(args[1:]) if args[:1] == ["run"] else None,
    "whisper": _always("Whisper", 4.0, 4, True),
    "whisperx": _always("Whisper", 4.0, 4, True),
    "whisper-cli": _always("Whisper", 3.0, 4, True),
    "ollama": _ollama,
    "llama-cli": _always("local model", 6.0, 2, True),
    "llama-server": _always("local model", 6.0, 2, True),
    "mlx_lm.generate": _always("local model", 6.0, 2, True),
    "mlx_lm.lora": _always("model training", 8.0, 2, True),
    "torchrun": _always("model training", 8.0, 4, True),
    # Desktop apps and devices
    "open": _open,
    "simctl": _simctl,
    "emulator": lambda args: Workload("Android emulator", 4.0, 2, app="qemu-system") if _has(args, "-avd") else None,
}

PYTHON = re.compile(r"python[\d.]*$")
SHELL = re.compile(r"(ba|z|da|k)?sh$")
KEYWORDS = {"do", "then", "else", "elif", "if", "while", "until", "!", "{", "time"}
# Commands that run another command, with the options that take a value.
WRAPPERS = {
    "sudo": {"-u", "-g"}, "nice": {"-n"}, "nohup": set(), "env": {"-u", "-S"}, "exec": {"-a"},
    "command": set(), "caffeinate": {"-t", "-w"}, "arch": set(), "xcrun": {"--sdk"},
    "taskpolicy": {"-c", "-t", "-l", "-p"}, "timeout": {"-s", "-k"}, "gtimeout": {"-s", "-k"},
    "xargs": {"-n", "-P", "-I", "-L", "-s", "-d", "-a"}, "stdbuf": {"-i", "-o", "-e"},
}


def match_argv(argv: Args) -> Optional[Workload]:
    """The workload for a command that has already been split into words."""
    argv = _unwrap(argv)
    if not argv:
        return None
    program = os.path.basename(argv[0]).lower()
    if SHELL.match(program):
        script = _shell_script(argv)
        found = find_heavy(script) if script else []
        return max((h.workload for h in found), key=lambda w: w.mem_gb, default=None)
    if PYTHON.match(program):
        return _python(argv[1:])
    rule = PROGRAMS.get(program)
    return rule(argv[1:]) if rule else None


def _shell_script(argv: Args) -> str:
    """The text given to `sh -c`, including combined flags such as -lc."""
    for i, arg in enumerate(argv[1:], 1):
        if re.match(r"-[a-z]*c$", arg):
            return argv[i + 1] if i + 1 < len(argv) else ""
        if not arg.startswith("-"):
            break
    return ""


def _unwrap(argv: Args) -> Args:
    """Drop variable assignments and commands like nice or sudo from the front."""
    while argv:
        word = argv[0]
        name = os.path.basename(word)
        if word in KEYWORDS or re.match(r"[A-Za-z_]\w*=", word):
            argv = argv[1:]
        elif name in WRAPPERS:
            argv = argv[1:]
            while argv and argv[0].startswith("-"):
                argv = argv[2:] if argv[0] in WRAPPERS[name] else argv[1:]
            if name in ("timeout", "gtimeout"):
                argv = argv[1:]
        else:
            break
    return argv


def find_heavy(command: str) -> List[Heavy]:
    """Every heavy command in a line of shell that is not already managed."""
    found = []
    for words in _split_commands(command):
        for word in words:
            for inner in re.findall(r"\$\((.+)\)|`([^`]+)`", word, re.S):
                found += find_heavy(inner[0] or inner[1])
        argv = _unwrap(words)
        if not argv or os.path.basename(argv[0]) == "stopcrashing":
            continue
        workload = match_argv(argv)
        if workload:
            found.append(Heavy(workload, " ".join(shlex.quote(w) for w in argv)))
    return found


def _split_commands(command: str) -> List[Args]:
    """Split shell text into simple commands, each a list of words."""
    # The body of a heredoc is data, not commands.
    command = re.sub(r"<<-?\s*(['\"]?)(\w+)\1([^\n]*)\n.*?\n\s*\2(?=\n|$)", r"\3", command, flags=re.S)
    command = command.replace("\\\n", " ")
    lexer = shlex.shlex(command, posix=True, punctuation_chars=";&|()\n")
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    lexer.commenters = ""
    commands: List[Args] = [[]]
    comment = False
    try:
        for token in lexer:
            if token and set(token) <= set(";&|()\n"):
                comment = comment and "\n" not in token
                commands.append([])
            elif token.startswith("#"):
                comment = True
            elif not comment:
                commands[-1].append(token)
    except ValueError:
        pass  # unbalanced quotes: use what was understood so far
    return [c for c in commands if c]
