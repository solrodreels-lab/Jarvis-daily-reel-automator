"""Cuts the footage to the narration, burns in captions, mixes music, renders the final 9:16 MP4."""
import glob
import os
import random

from .util import ROOT, log, run


def _render_shot(shot, out, W, H, fps):
    zoom = random.choice([True, False])
    vf = (f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1,fps={fps}")
    if zoom:  # gentle push-in for movement
        frames = max(int(shot["length"] * fps), 1)
        vf += (f",scale={int(W * 1.12)}:-2,zoompan=z='min(1+0.10*on/{frames},1.10)':"
               f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s={W}x{H}:fps={fps}")
    vf += ",eq=contrast=1.05:saturation=0.92,format=yuv420p"
    run(["ffmpeg", "-y", "-ss", f"{shot['start']:.2f}", "-stream_loop", "-1", "-i", shot["path"],
         "-t", f"{shot['length']:.3f}", "-vf", vf, "-an", "-c:v", "libx264", "-preset", "veryfast",
         "-crf", "20", "-r", str(fps), out])


def render_video(cfg, story, captions_path, workdir, out_path):
    v = cfg["video"]
    W, H, fps = v["width"], v["height"], v["fps"]

    shot_files = []
    n = 0
    for scene in story["scenes"]:
        for shot in scene["shots"]:
            out = os.path.join(workdir, f"shot_{n:03d}.mp4")
            _render_shot(shot, out, W, H, fps)
            shot_files.append(out)
            n += 1
    log(f"Rendered {n} shots")

    concat_list = os.path.join(workdir, "shots.txt")
    with open(concat_list, "w") as f:
        f.writelines(f"file '{p}'\n" for p in shot_files)
    joined = os.path.join(workdir, "joined.mp4")
    run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", concat_list, "-c", "copy", joined])

    music = glob.glob(os.path.join(ROOT, "music", "*.mp3")) + glob.glob(os.path.join(ROOT, "music", "*.m4a"))
    total = story["duration"] + 0.6
    subs = captions_path.replace("\\", "/").replace(":", r"\:")
    fonts_dir = os.path.join(ROOT, "fonts").replace("\\", "/").replace(":", r"\:")
    sub_filter = f"subtitles='{subs}'" + (f":fontsdir='{fonts_dir}'" if os.path.isdir(os.path.join(ROOT, "fonts")) else "")

    cmd = ["ffmpeg", "-y", "-i", joined, "-i", story["voice_track"]]
    if music:
        track = random.choice(music)
        story["music"] = os.path.basename(track)
        cmd += ["-stream_loop", "-1", "-i", track]
        afilter = (f"[1:a]volume=1.0[vo];[2:a]volume={v.get('music_volume', 0.12)},"
                   f"afade=t=out:st={total - 1.5:.2f}:d=1.5[mu];"
                   f"[vo][mu]amix=inputs=2:duration=first:dropout_transition=0,apad=pad_dur=0.6[a]")
    else:
        afilter = "[1:a]apad=pad_dur=0.6[a]"
    cmd += ["-filter_complex", f"[0:v]tpad=stop_mode=clone:stop_duration=0.8,{sub_filter},fade=t=out:st={total - 0.5:.2f}:d=0.5[v];{afilter}",
            "-map", "[v]", "-map", "[a]", "-t", f"{total:.2f}",
            "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p", "-profile:v", "high",
            "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-movflags", "+faststart", out_path]
    run(cmd)
    log(f"Final video: {out_path} ({os.path.getsize(out_path) / 1e6:.1f} MB, {total:.1f}s)")
    return out_path
