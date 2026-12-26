import unittest

import context  # noqa: F401
from stopcrashing_lib.workloads import find_heavy, match_argv


def names(command):
    return [h.workload.name for h in find_heavy(command)]


class FindHeavy(unittest.TestCase):
    def test_heavy_commands_are_found(self):
        cases = {
            "ffmpeg -i a.mov -c:v libx264 b.mp4": ["ffmpeg"],
            "ffmpeg -i a.mov -c:v h264_videotoolbox b.mp4": ["ffmpeg (hardware encoder)"],
            "cd app && npm run build": ["build script"],
            "pnpm --silent test:e2e": ["test:e2e script"],
            "npx --yes playwright test": ["Playwright"],
            "FOO=1 nice -n 5 cargo build --release 2>&1 | tail -5": ["cargo"],
            "/Applications/Blender.app/Contents/MacOS/Blender -b s.blend -a": ["Blender render"],
            "blender -b s.blend -a -- --cycles-device CPU": ["Blender render (CPU)"],
            "for f in *.mov; do ffmpeg -i $f $f.mp4; done": ["ffmpeg"],
            "ls *.mov | xargs -P 4 -I{} ffmpeg -i {} {}.mp4": ["ffmpeg"],
            "bash -lc 'xcodebuild -scheme App build'": ["xcodebuild"],
            "xcrun simctl boot 'iPhone 17'": ["iOS Simulator"],
            "python3 -m whisper talk.wav": ["Whisper"],
            "pytest -n auto": ["pytest (parallel)"],
            'open -a "Roblox Studio"': ["Roblox Studio"],
            "open /Applications/Blender.app": ["Blender"],
            "echo hi # note\ncargo test": ["cargo"],
            'x="$(cargo build)"': ["cargo"],
            "ffmpeg -i a b.mp4 & blender -b s.blend -a & wait": ["ffmpeg", "Blender render"],
            "./gradlew \\\n  assembleDebug": ["Gradle"],
            "parallel -j 4 ffmpeg -i {} {.}.mp4 ::: *.mov": ["ffmpeg"],
            "uv run --with numpy pytest -n 8": ["pytest (parallel)"],
            "eas build --local -p ios": ["EAS local build"],
            "docker-compose up --build": ["docker build"],
            "qemu-system-aarch64 -m 4G": ["virtual machine"],
            "python -m torch.distributed.run train.py": ["model training"],
            "jupyter nbconvert --to html --execute a.ipynb": ["notebook run"],
            "open -a 'Adobe Premiere Pro 2026'": ["Adobe Premiere Pro"],
            "open '/Applications/Ableton Live 12 Suite.app'": ["Ableton Live"],
        }
        for command, expected in cases.items():
            with self.subTest(command):
                self.assertEqual(names(command), expected)

    def test_light_commands_are_left_alone(self):
        for command in [
            "ls -la", "ffmpeg -version", "ffprobe a.mp4", "ffmpeg -i a.mp4 -c copy b.mkv",
            "ffmpeg -ss 3 -i a.mp4 -frames:v 1 still.png", "xcodebuild -list", "make clean",
            "npm install", "npm run dev", "git commit -m 'cargo build && ffmpeg -i a b'",
            "grep -rn 'cargo build' .", "echo cargo build", "# cargo build", "pytest tests/test_a.py",
            "cat > notes.txt <<'EOF'\ncargo build\nffmpeg -i a b\nEOF", "docker ps", "open -a Safari",
            "which ffmpeg blender", "cargo --version", "eas build -p ios", "docker compose up -d", "tox", "ollama list",
            "jupyter lab", "go version", "nix develop", "echo 'unbalanced",
        ]:
            with self.subTest(command):
                self.assertEqual(names(command), [])

    def test_managed_commands_are_skipped_but_their_neighbors_are_not(self):
        self.assertEqual(names("/x/stopcrashing run -- cargo build"), [])
        self.assertEqual(names("/x/stopcrashing run -- cargo build && ffmpeg -i a b.mp4"), ["ffmpeg"])

    def test_shell_script_counts_as_its_heaviest_part(self):
        workload = match_argv(["sh", "-c", "tsc && xcodebuild build"])
        self.assertEqual(workload.name, "xcodebuild")


if __name__ == "__main__":
    unittest.main()
