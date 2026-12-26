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
        return Workload(f"{script} script", 2.0, ALL)
    return None


def _npx(args: Args) -> Optional[Workload]:
    while args and args[0].startswith("-"):
        args = args[2:] if args[0] in ("-p", "--package") else args[1:]
    return match_argv(args)


def _after_options(args: Args) -> Args:
    """Skip the options of a command such as `uv run --with x pytest`."""
    while args and args[0].startswith("-"):
        args = args[2:] if args[0] in ("--with", "--python", "-p", "--extra", "--group", "--env-file") else args[1:]
    return args


def _pytest(args: Args) -> Optional[Workload]:
    # Plain pytest is one process. With xdist it starts one per core.
    parallel = any(re.match(r"-n(\d|auto|logical|$)|--numprocesses", a) for a in args)
    return Workload("pytest (parallel)", 2.5, ALL) if parallel else None


def _python(args: Args) -> Optional[Workload]:
    if "-m" in args:
        rest = args[args.index("-m") + 1:]
        return match_argv(rest) if rest else None
    return None


def _eas(args: Args) -> Optional[Workload]:
    # Without --local, Expo builds on its own servers.
    return Workload("EAS local build", 4.0, ALL) if "--local" in args else None


def _notebook(args: Args) -> Optional[Workload]:
    return Workload("notebook run", 3.0, 2) if "--execute" in args else None


def _matlab(args: Args) -> Optional[Workload]:
    return Workload("MATLAB", 4.0, 4) if _has(args, "-batch", "-r") else None


def _flagged(name: str, mem: float, cores: float, *flags: str, gpu: bool = False) -> Callable[[Args], Optional[Workload]]:
    """Heavy only when one of these options is given."""
    def match(args: Args) -> Optional[Workload]:
        return Workload(name, mem, cores, gpu) if any(a.split("=")[0] in flags for a in args) else None
    return match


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


def _app(name: str, mem: float, process: str = "", gpu: bool = False) -> Workload:
    return Workload(name, mem, 2, gpu, process or name)


# Keyed by how people and `open -a` name them. Version numbers and years are ignored.
DESKTOP_APPS = {
    # Games and 3D
    "robloxstudio": _app("Roblox Studio", 4.0, "RobloxStudio", True),
    "roblox studio": _app("Roblox Studio", 4.0, "RobloxStudio", True),
    "blender": _app("Blender", 4.0, gpu=True),
    "unity": _app("Unity", 5.0, gpu=True),
    "unity hub": _app("Unity", 5.0, gpu=True),
    "unrealeditor": _app("Unreal Editor", 10.0, "UnrealEditor", True),
    "unreal editor": _app("Unreal Editor", 10.0, "UnrealEditor", True),
    "godot": _app("Godot", 2.0, gpu=True),
    "maya": _app("Maya", 5.0, gpu=True),
    "cinema 4d": _app("Cinema 4D", 5.0, gpu=True),
    "houdini": _app("Houdini", 6.0, gpu=True),
    "zbrush": _app("ZBrush", 4.0),
    # Video, photo and audio
    "final cut pro": _app("Final Cut Pro", 5.0, gpu=True),
    "davinci resolve": _app("DaVinci Resolve", 6.0, gpu=True),
    "adobe premiere pro": _app("Adobe Premiere Pro", 6.0, gpu=True),
    "adobe after effects": _app("Adobe After Effects", 8.0, "After Effects", True),
    "adobe media encoder": _app("Adobe Media Encoder", 4.0, gpu=True),
    "adobe photoshop": _app("Adobe Photoshop", 4.0, gpu=True),
    "adobe illustrator": _app("Adobe Illustrator", 3.0),
    "adobe lightroom classic": _app("Adobe Lightroom Classic", 4.0, gpu=True),
    "motion": _app("Motion", 3.0, gpu=True),
    "compressor": _app("Compressor", 3.0, gpu=True),
    "logic pro": _app("Logic Pro", 3.0),
    "ableton live": _app("Ableton Live", 3.0),
    "obs": _app("OBS", 1.5, gpu=True),
    # Development
    "xcode": _app("Xcode", 3.0),
    "simulator": _app("iOS Simulator", 3.0, "Simulator"),
    "android studio": _app("Android Studio", 4.0),
    "intellij idea": _app("IntelliJ IDEA", 3.0),
    "pycharm": _app("PyCharm", 3.0),
    "webstorm": _app("WebStorm", 3.0),
    "rider": _app("Rider", 3.0),
    "clion": _app("CLion", 3.0),
    # Virtual machines and models
    "docker": _app("Docker Desktop", 4.0, "com.docker"),
    "docker desktop": _app("Docker Desktop", 4.0, "com.docker"),
    "orbstack": _app("OrbStack", 3.0),
    "parallels desktop": _app("Parallels Desktop", 6.0, "Parallels"),
    "vmware fusion": _app("VMware Fusion", 6.0),
    "utm": _app("UTM", 4.0),
    "virtualbox": _app("VirtualBox", 4.0),
    "lm studio": _app("LM Studio", 6.0, gpu=True),
}


def desktop_app(name: str) -> Optional[Workload]:
    """Accepts "Blender", "Blender.app", "Blender 5.1" or a full path."""
    name = re.sub(r"\.app/?$", "", os.path.basename(name.rstrip("/"))).lower()
    return DESKTOP_APPS.get(name) or DESKTOP_APPS.get(re.sub(r"[\s-]*(cc |ce |v)?\d[\d.]*( suite| standard| pro)?$", "", name))


def _open(args: Args) -> Optional[Workload]:
    for i, arg in enumerate(args):
        if arg == "-a" and i + 1 < len(args):
            target = args[i + 1]
        elif arg.endswith(".app") or arg.endswith(".app/"):
            target = arg
        else:
            continue
        return desktop_app(target)
    return None


def _always(name: str, mem: float, cores: float, gpu: bool = False) -> Callable[[Args], Optional[Workload]]:
    def match(args: Args) -> Optional[Workload]:
        return None if _has(args, "--version", "--help", "-h", "-V") else Workload(name, mem, cores, gpu)
    return match


PROGRAMS = {
    # Video and audio
    "ffmpeg": _ffmpeg,
    "handbrakecli": _always("HandBrake", 2.0, ALL),
    "x264": _always("x264", 2.0, ALL),
    "x265": _always("x265", 3.0, ALL),
    "svtav1encapp": _always("SVT-AV1", 4.0, ALL),
    "aomenc": _always("AV1 encode", 3.0, 4),
    "rav1e": _always("AV1 encode", 3.0, 4),
    "ab-av1": _always("AV1 encode", 4.0, ALL),
    "av1an": _always("AV1 encode", 8.0, ALL),
    "melt": _always("MLT render", 2.0, ALL),
    "aerender": _always("After Effects render", 8.0, ALL, True),
    "remotion": _subcommands("Remotion render", 4.0, "render", "bundle", "benchmark"),
    "manim": _always("Manim render", 2.0, 2),
    "auto-editor": _always("auto-editor", 2.0, ALL),
    "demucs": _always("Demucs", 4.0, 4, True),
    "realesrgan-ncnn-vulkan": _always("upscale", 3.0, 2, True),
    # 3D, games and print
    "blender": _blender,
    "hython": _always("Houdini", 5.0, ALL),
    "hbatch": _always("Houdini", 5.0, ALL),
    "husk": _always("Houdini render", 6.0, ALL),
    "mantra": _always("Houdini render", 5.0, ALL),
    "povray": _always("POV-Ray", 1.5, ALL),
    "openscad": _flagged("OpenSCAD", 2.0, 1, "-o"),
    "colmap": _subcommands("COLMAP", 6.0, "automatic_reconstructor", "feature_extractor", "exhaustive_matcher",
                           "mapper", "patch_match_stereo", "stereo_fusion"),
    "meshroom_batch": _always("Meshroom", 8.0, ALL, True),
    "unity": _unity,
    "unrealeditor": _always("Unreal Editor", 10.0, ALL, True),
    "unrealeditor-cmd": _always("Unreal build", 10.0, ALL),
    "unrealbuildtool": _always("Unreal build", 10.0, ALL),
    "runuat.sh": _always("Unreal build", 10.0, ALL),
    "runuat.command": _always("Unreal build", 10.0, ALL),
    "godot": _godot,
    "godot4": _godot,
    # Native builds
    "xcodebuild": _xcodebuild,
    "swift": _subcommands("Swift build", 3.0, "build", "test", "run"),
    "cargo": _subcommands("cargo", 3.0, "build", "b", "test", "t", "run", "r", "check", "c", "clippy", "bench",
                          "install", "nextest", "doc", "tauri", "llvm-cov", "zigbuild"),
    "trunk": _subcommands("Trunk build", 2.0, "build"),
    "wasm-pack": _subcommands("wasm-pack", 2.0, "build", "test"),
    "go": _subcommands("go build", 2.0, "build", "test", "install"),
    "zig": _subcommands("Zig build", 2.0, "build"),
    "make": _make,
    "gmake": _make,
    "ninja": _make,
    "cmake": _cmake,
    "ctest": _flagged("CTest (parallel)", 2.0, ALL, "-j", "--parallel"),
    "meson": _subcommands("Meson build", 3.0, "compile", "test"),
    "scons": _always("SCons", 3.0, ALL),
    "bazel": _subcommands("Bazel", 4.0, "build", "test", "run"),
    "bazelisk": _subcommands("Bazel", 4.0, "build", "test", "run"),
    "buck2": _subcommands("Buck2", 4.0, "build", "test", "run"),
    "gradle": _gradle,
    "gradlew": _gradle,
    "mvn": _always("Maven", 3.0, ALL),
    "mvnw": _always("Maven", 3.0, ALL),
    "sbt": _always("sbt", 3.0, ALL),
    "dotnet": _subcommands("dotnet build", 3.0, "build", "test", "publish"),
    "msbuild": _always("MSBuild", 3.0, ALL),
    "stack": _subcommands("Haskell build", 4.0, "build", "test", "install"),
    "cabal": _subcommands("Haskell build", 4.0, "build", "test", "install"),
    "nix-build": _always("Nix build", 4.0, ALL),
    "nix": _subcommands("Nix build", 4.0, "build"),
    "nixos-rebuild": _always("Nix build", 4.0, ALL),
    # Mobile
    "flutter": _subcommands("Flutter build", 4.0, "build", "run", "test"),
    "fastlane": _always("fastlane", 4.0, ALL),
    "expo": _subcommands("Expo build", 4.0, "run:ios", "run:android", "export"),
    "eas": _eas,
    "react-native": _subcommands("React Native build", 4.0, "run-ios", "run-android", "bundle", "build-ios", "build-android"),
    "detox": _subcommands("Detox", 4.0, "build", "test"),
    "simctl": _simctl,
    "emulator": lambda args: Workload("Android emulator", 4.0, 2, app="qemu-system") if _has(args, "-avd") else None,
    # Containers and virtual machines
    "docker": _docker,
    "podman": _docker,
    "nerdctl": _docker,
    "docker-compose": lambda args: _docker(["compose", *args]),
    "buildah": _subcommands("container build", 3.0, "build", "bud"),
    "packer": _subcommands("Packer build", 4.0, "build"),
    "act": _always("act", 4.0, 4),
    "vagrant": _subcommands("virtual machine", 4.0, "up"),
    "minikube": _subcommands("minikube", 4.0, "start"),
    "colima": _subcommands("Colima", 3.0, "start"),
    # Web
    "npm": _package_script,
    "pnpm": _package_script,
    "yarn": _package_script,
    "bun": _package_script,
    "deno": _subcommands("Deno", 2.0, "test", "bench", "compile"),
    "npx": _npx,
    "bunx": _npx,
    "pnpx": _npx,
    "next": _subcommands("Next.js build", 3.0, "build"),
    "nuxt": _subcommands("Nuxt build", 3.0, "build", "generate"),
    "nuxi": _subcommands("Nuxt build", 3.0, "build", "generate"),
    "astro": _subcommands("Astro build", 2.0, "build"),
    "gatsby": _subcommands("Gatsby build", 3.0, "build"),
    "remix": _subcommands("Remix build", 2.0, "vite:build", "build"),
    "ng": _subcommands("Angular build", 3.0, "build", "test"),
    "vue-cli-service": _subcommands("Vue build", 2.0, "build"),
    "react-scripts": _subcommands("React build", 2.5, "build", "test"),
    "storybook": _subcommands("Storybook build", 3.0, "build"),
    "vite": _subcommands("Vite build", 2.0, "build"),
    "webpack": _always("webpack", 2.0, 2),
    "rspack": _subcommands("Rspack build", 2.0, "build"),
    "parcel": _subcommands("Parcel build", 2.0, "build"),
    "turbo": _always("Turborepo", 4.0, ALL),
    "nx": _always("Nx", 4.0, ALL),
    "lerna": _subcommands("Lerna", 4.0, "run"),
    "tsc": _always("tsc", 1.5, 2),
    "electron-builder": _always("electron-builder", 2.0, ALL),
    "electron-forge": _subcommands("Electron Forge", 2.0, "make", "package", "publish"),
    "tauri": _subcommands("Tauri build", 3.0, "build"),
    # Test runners
    "jest": _always("Jest", 2.5, ALL),
    "vitest": _always("Vitest", 2.5, ALL),
    "playwright": _subcommands("Playwright", 3.0, "test"),
    "cypress": _subcommands("Cypress", 3.0, "run"),
    "wdio": _always("WebdriverIO", 3.0, 4),
    "karma": _subcommands("Karma", 2.0, "start"),
    "pytest": _pytest,
    "py.test": _pytest,
    "tox": _flagged("tox (parallel)", 2.5, ALL, "-p", "--parallel"),
    "parallel_rspec": _always("RSpec (parallel)", 3.0, ALL),
    "paratest": _always("ParaTest", 2.0, ALL),
    "k6": _subcommands("k6 load test", 2.0, "run"),
    # Python, data and documents
    "uv": lambda args: match_argv(_after_options(args[1:])) if args[:1] == ["run"] else None,
    "poetry": lambda args: match_argv(args[1:]) if args[:1] == ["run"] else None,
    "pipenv": lambda args: match_argv(args[1:]) if args[:1] == ["run"] else None,
    "jupyter": _notebook,
    "papermill": _always("notebook run", 3.0, 2),
    "snakemake": _always("Snakemake", 4.0, ALL),
    "nextflow": _subcommands("Nextflow", 4.0, "run"),
    "spark-submit": _always("Spark", 4.0, ALL),
    "matlab": _matlab,
    "ocrmypdf": _always("OCR", 2.0, ALL),
    # Models
    "whisper": _always("Whisper", 4.0, 4, True),
    "whisperx": _always("Whisper", 4.0, 4, True),
    "whisper-cli": _always("Whisper", 3.0, 4, True),
    "mlx_whisper": _always("Whisper", 3.0, 2, True),
    "insanely-fast-whisper": _always("Whisper", 5.0, 2, True),
    "ollama": _ollama,
    "lms": _subcommands("local model", 6.0, "load"),
    "llama-cli": _always("local model", 6.0, 2, True),
    "llama-server": _always("local model", 6.0, 2, True),
    "llama-quantize": _always("model conversion", 6.0, ALL),
    "vllm": _always("local model", 8.0, 2, True),
    "mlx_lm.generate": _always("local model", 6.0, 2, True),
    "mlx_lm.server": _always("local model", 6.0, 2, True),
    "mlx_lm.convert": _always("model conversion", 8.0, 2, True),
    "mlx_lm.lora": _always("model training", 8.0, 2, True),
    "torchrun": _always("model training", 8.0, 4, True),
    "torch.distributed.run": _always("model training", 8.0, 4, True),
    "accelerate": _subcommands("model training", 8.0, "launch"),
    "deepspeed": _always("model training", 8.0, 4, True),
    "yolo": _always("YOLO", 4.0, 4, True),
    # Opening desktop apps
    "open": _open,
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
    "parallel": {"-j", "--jobs", "-a", "--joblog", "--results"}, "ionice": {"-c", "-n"}, "systemd-inhibit": set(),
    "dotenv": {"-e"}, "cross-env": set(),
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
    if program.startswith("qemu-system-"):
        return Workload("virtual machine", 4.0, 2)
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
