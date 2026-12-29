"""Join the three local, silent screen recordings made by 'npm run tour'."""

import subprocess
from pathlib import Path

from imageio_ffmpeg import count_frames_and_secs, get_ffmpeg_exe

ROOT = Path(__file__).resolve().parents[1]
CLIPS = ROOT / "var" / "release" / "clips"


def render() -> None:
    target = ROOT / "docs" / "media" / "doclens-v1.0.mp4"
    target.parent.mkdir(exist_ok=True, parents=True)
    inputs, stages = [], []
    for i, scenario in enumerate("ABC"):
        inputs.extend(["-i", str(CLIPS / (scenario + ".webm"))])
        # Wait until the chapter heading is visible before the cut.
        stages.append(f"[{i}:v]trim=start=0.36,setpts=PTS-STARTPTS,fps=25[{scenario}]")
    stages.append("[A][B][C]concat=n=3:v=1:a=0[v]")
    tmp = CLIPS / "joined.mp4"
    subprocess.run(
        [
            get_ffmpeg_exe(),
            "-nostdin",
            "-v",
            "error",
            "-y",
            *inputs,
            "-filter_complex",
            ";".join(stages),
            "-map",
            "[v]",
            "-map_metadata",
            "-1",
            "-an",
            "-c:v",
            "libx264",
            "-crf",
            "17",
            "-preset",
            "medium",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            str(tmp),
        ],
        check=True,
    )
    frames, duration = count_frames_and_secs(str(tmp))
    if not 60 <= duration <= 90 or frames < 1500:
        raise ValueError(f"Длительность {duration:.2f} с за пределами 60–90 с")
    tmp.replace(target)
    print(
        f"{target.name} · {frames} кадров · {duration:.2f} с · {target.stat().st_size} байт"
    )


if __name__ == "__main__":
    render()
