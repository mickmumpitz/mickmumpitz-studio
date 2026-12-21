"""Check that the model files of the MICKMUMPITZ H3R realism pack are in the right ComfyUI folders with the right size.

    python verify_models.py <path to ComfyUI>                  # sizes only (seconds)
    python verify_models.py <path to ComfyUI> --sha256         # also SHA-256 where a published hash is known (minutes)
    python verify_models.py <path to ComfyUI> --set image      # check one set only: video | image | extra | all

Uses only the Python standard library; any Python 3.8+ works (e.g. ComfyUI's python_embeded).
extra_model_paths.yaml is not read: pass the folder that contains "models", or the models folder itself.
Exit code 0 = every file of the checked sets that is marked "required" is present with the right size.
The list is the same as MODELS.md; sizes are exact bytes.
"""
import hashlib
import os
import sys

# (set, level, folder, file, size in bytes, sha256 or None)
# set:   video  = H3R-VIDEO / IMAGE / CHARACTER-SHEET / TURNAROUND / VOICE / UPSCALE (MiniMax H3 Ref2VA)
#        image  = H3R-CHARACTER-CREATOR and H3R-360 (MiniMax H3-Image)
#        extra  = files only one workflow or one switch needs
# level: required | workflow | optional | alternative
MODELS = [
    ("video", "required", "diffusion_models", "minimax_h3_ref2va_pruned_int8_convrot.safetensors", 20970379616,
     "9255f52b6677845ad238f20dfaafa94727053694127ab7f255c048f0f9365779"),
    ("video", "required", "text_encoders", "qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors", 15687142551,
     "35a88d51044231fe332301d7a62aa81e3f2cba62febeb446e2c1e3e0ef76f2c6"),
    ("video", "required", "vae", "minimax_h3_video_vae_fp16.safetensors", 5207808496,
     "7c1f131492e7eddacaac9069a61b81bdd39de5cc96561e677c5eab1cdce5e522"),
    ("video", "required", "vae", "minimax_h3_audio_vae_fp32.safetensors", 605254808,
     "8e505d95dd1561d47abd43d4238fd40d9bb1ae9e147ed0a4cba778d76ae4db48"),
    ("video", "required", "loras", "h3-realism-people-t2v-i2v-r2v.safetensors", 131229656, None),
    ("video", "optional", "loras", "AmateurHour_H3_000017500.safetensors", 155110288, None),
    ("video", "required", "loras", "minimax_h3_turbo_v4_step600_ema_pruned_comfyui.safetensors", 620285592,
     "7098acf3ee75028fd9fcd948f50fcc8d995057fabb76f86bd3ca2c0ffc58e409"),
    ("image", "required", "diffusion_models", "minimax_h3_image_pruned_int8_convrot.safetensors", 20979314802, None),
    ("image", "required", "text_encoders", "qwen3vl_32b_minimax_h3_int8_convrot.safetensors", 27141342152,
     "bc2ced0fbea64757fa9acddccfc0b3f4819d1dcf1da6c124d690d368be283923"),
    ("image", "required", "vae", "minimax_h3_image_vae_fp16.safetensors", 1168505312, None),
    ("extra", "workflow", "loras", "minimax_h3_flf2v_lora_v1.safetensors", 155111424,
     "14f13e3effaf3e729fdc0c97680344aa63f473be0c55963f963d718b3db2a4d4"),
    ("extra", "workflow", "model_patches", "minimax_h3_fun_controlnet_union_2.0_pruned_int8_convrot.safetensors", 4531220608,
     "890af58bb350f0c2f6c409b1c67ea8f4196654297d037769b72de1e6f504c612"),
    ("extra", "optional", "loras", "minimax_h3_ref2v_turbo_silver_dareties_comfy_pruned_v2.safetensors", 1105883213, None),
    ("extra", "optional", "loras", "dmad_minimax_h3_4step_lora_critic_comfyui.safetensors", 1957167112, None),
    ("extra", "alternative", "diffusion_models", "minimax_h3_ref2va_pruned_w4a8_mixed.safetensors", 11770657048,
     "de2c6c29c4ee702b45e48e40daae3834aeee58ab681c732d9152589a87c89910"),
    ("extra", "alternative", "vae", "minimax_h3_video_vae_int8_convrot.safetensors", 3171670912,  # Kijai's; Comfy-Org's same-name file is 2811065184 B
     "9bb2d96f218c76babd85e0611b85ca8fb330a90546c01a0005e8a58a59593410"),
]
# not checked here: the ERP outpaint LoRA of H3R-360 comes from Hugging Face (not inside the pack); the setup agent checks it (see MODELS.md)
ALIASES = {"text_encoders": ["text_encoders", "clip"], "diffusion_models": ["diffusion_models", "unet"]}


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(16 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def find(models_dir, folder, name):
    for sub in ALIASES.get(folder, [folder]):
        base = os.path.join(models_dir, sub)
        for root, _, files in os.walk(base):  # sub-folders are fine, ComfyUI lists them as "sub/name"
            if name in files:
                return os.path.join(root, name)
    return None


def main():
    if len(sys.argv) < 2 or sys.argv[1].startswith("--"):
        print(__doc__)
        return 2
    root = sys.argv[1]
    models_dir = root if os.path.basename(os.path.normpath(root)) == "models" else os.path.join(root, "models")
    check_hash = "--sha256" in sys.argv
    want = sys.argv[sys.argv.index("--set") + 1] if "--set" in sys.argv else "all"
    bad = 0
    for group, level, folder, name, size, digest in MODELS:
        if want != "all" and group != want:
            continue
        p = find(models_dir, folder, name)
        if not p:
            status = {"alternative": "not there (fine: a smaller version, only needed instead of the standard file)",
                      "optional": "not there (optional)"}.get(level, "MISSING")
            if level == "required":
                bad += 1
        elif os.path.getsize(p) != size:
            status = f"WRONG SIZE {os.path.getsize(p)} (expected {size}) - re-download"
            bad += 1
        elif check_hash and digest and sha256(p) != digest:
            status = "WRONG SHA-256 - re-download"
            bad += 1
        else:
            status = "ok" + (" (sha256 ok)" if check_hash and digest else "")
        print(f"[{group:6}|{level:11}] {folder}/{name}: {status}")
    print("\nALL REQUIRED MODELS OK" if bad == 0 else f"\n{bad} problem(s) - see above")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
