
import subprocess
import shutil
import os


IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png"}


def export_project(project, output_path: str):

    if not shutil.which("ffmpeg"):
        raise RuntimeError(
            "FFmpeg not found in PATH. Install: winget install Gyan.FFmpeg"
        )

    clips = sorted(
        project.clips,
        key=lambda c: c.timeline_start
    )

    if not clips:
        raise ValueError("No clips to export")

    w, h = project.resolution
    fps = project.fps

    inputs = []
    filters = []

    for i, clip in enumerate(clips):

        ext = os.path.splitext(clip.source)[1].lower()
        is_image = ext in IMAGE_EXTENSIONS

        duration = clip.source_out - clip.source_in

        if duration <= 0:
            raise ValueError(f"Duración inválida en el clip: {clip.source}")

        if is_image:
            inputs += [
                "-loop", "1",
                "-framerate", str(fps),
                "-t", str(duration),
                "-i", clip.source
            ]

            filters.append(
                f"[{i}:v]trim=duration={duration},"
                f"setpts=PTS-STARTPTS,"
                f"scale={w}:{h}:force_original_aspect_ratio=decrease,"
                f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,"
                f"setsar=1,"
                f"fps={fps},format=yuv420p[v{i}];"
            )

            filters.append(
                f"anullsrc=r=48000:cl=stereo,"
                f"atrim=duration={duration},"
                f"asetpts=PTS-STARTPTS[a{i}];"
            )

        else:
            inputs += ["-i", clip.source]

            filters.append(
                f"[{i}:v]trim=start={clip.source_in}:end={clip.source_out},"
                f"setpts=PTS-STARTPTS,"
                f"scale={w}:{h}:force_original_aspect_ratio=decrease,"
                f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,"
                f"setsar=1,"
                f"fps={fps},format=yuv420p[v{i}];"
            )

            filters.append(
                f"[{i}:a]atrim=start={clip.source_in}:end={clip.source_out},"
                f"asetpts=PTS-STARTPTS[a{i}];"
            )

    current_v = "v0"
    current_a = "a0"
    offset = 0.0

    for i in range(1, len(clips)):

        prev = clips[i - 1]
        trans = prev.transition_after

        if trans and trans.get("type") == "fade":

            d = float(trans.get("duration", 0.5))

            filters.append(
                f"[{current_v}][v{i}]"
                f"xfade=transition=fade:duration={d}:offset={offset}[vx{i}];"
            )

            filters.append(
                f"[{current_a}][a{i}]"
                f"acrossfade=d={d}:c1=tri:c2=tri[ax{i}];"
            )

            current_v = f"vx{i}"
            current_a = f"ax{i}"

            offset += prev.duration - d

        else:

            filters.append(
                f"[{current_v}][v{i}]concat=n=2:v=1:a=0[vx{i}];"
            )

            filters.append(
                f"[{current_a}][a{i}]concat=n=2:v=0:a=1[ax{i}];"
            )

            current_v = f"vx{i}"
            current_a = f"ax{i}"

            offset += prev.duration

    cmd = [
        "ffmpeg",
        "-y",
        *inputs,
        "-filter_complex",
        " ".join(filters),
        "-map", f"[{current_v}]",
        "-map", f"[{current_a}]",
        "-c:v", "libx264",
        "-preset", "fast",
        "-crf", "23",
        "-c:a", "aac",
        "-b:a", "128k",
        output_path
    ]

    subprocess.run(cmd, check=True)
