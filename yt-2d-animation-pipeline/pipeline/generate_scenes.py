"""
Nano Banana (Gemini Image) Consistent Character & Scene Generator
Part of the Low-Cost YouTube 2D Comic Explainer Pipeline (BizLeak / TheMoneyStoryMedia style).

Step 1: Generates a locked Character Reference Sheet (Rohan - Indian business storyteller).
Step 2: Passes the Character Sheet as an image reference into every scene prompt so face,
        glasses, beard, hair, hoodie, and comic ink linework stay 100% consistent.
"""

import os
import sys
from pathlib import Path
from PIL import Image
from io import BytesIO
from google import genai
from google.genai import types

ASSETS_DIR = Path(__file__).resolve().parent.parent / "assets"
ASSETS_DIR.mkdir(parents=True, exist_ok=True)

# Prefer Nano Banana (gemini-2.5-flash-image) for low cost & fast turnaround
MODELS = [
    "gemini-2.5-flash-image",
    "gemini-3.1-flash-image-preview",
    "gemini-3-pro-image-preview",
]

STYLE_BIBLE = (
    "2D comic-book YouTube explainer illustration in the style of BizLeak and TheMoneyStoryMedia. "
    "Bold clean dark ink outlines, vibrant cel-shaded vector comic art, subtle Ben-Day halftone texture, "
    "rich editorial color palette (deep midnight navy #0F172A, warm saffron amber #F59E0B, cream #FEF3C7, "
    "emerald #10B981). Crisp 16:9 widescreen framing. STRICTLY NO text, NO letters, NO numbers, NO speech bubbles, NO watermarks."
)

CHARACTER_LOCK = (
    "Rohan, a charismatic 26-year-old Indian male host with neat short wavy black hair, "
    "trimmed short beard, thin round dark-rimmed glasses, expressive eyebrows, wearing a signature "
    "deep navy blue hoodie over a white crew-neck t-shirt."
)

SCENES = [
    (
        "scene1_hook.png",
        f"{STYLE_BIBLE} Using the EXACT same character Rohan from the reference sheet ({CHARACTER_LOCK}), "
        "medium shot on the left-center of the frame: Rohan leans forward with an intrigued, excited expression, "
        "holding up a glowing smartphone in his hand as dramatic lightning/speed lines burst behind him. "
        "Background: stylized comic-book Mumbai city skyline at dusk with glowing warm windows and purple-indigo sky. "
        "Leave clean breathing room on the right side for motion graphics."
    ),
    (
        "scene2_darkstore.png",
        f"{STYLE_BIBLE} Using the EXACT same character Rohan from the reference sheet ({CHARACTER_LOCK}), "
        "waist-up shot on the LEFT third of the frame: Rohan points confidently with his right hand toward the right side, "
        "explaining a smart business insight with a knowing smile. "
        "Background: stylized comic-book hyper-local urban dark store warehouse shelves packed with colorful grocery crates "
        "and a fast electric delivery scooter zipping out into city streets, tinted in deep indigo on the right half so data overlays pop cleanly."
    ),
    (
        "scene3_empire.png",
        f"{STYLE_BIBLE} Using the EXACT same character Rohan from the reference sheet ({CHARACTER_LOCK}), "
        "heroic medium shot on the LEFT side of the frame: Rohan stands proudly with arms crossed and a big confident grin. "
        "Background: dramatic comic-book sunburst in deep navy and warm gold behind him, stylized Indian city skyline "
        "with glowing golden upward arrows and subtle sparkling coins rising into the sky, leaving the right half dark and clean for a live valuation chart."
    ),
]


def generate_with_fallback(client: genai.Client, contents: list, aspect_ratio: str = "16:9") -> Image.Image:
    last_err = None
    for model_name in MODELS:
        try:
            print(f"  -> Trying model: {model_name} ...")
            response = client.models.generate_content(
                model=model_name,
                contents=contents,
                config=types.GenerateContentConfig(
                    response_modalities=["IMAGE"],
                    image_config=types.ImageConfig(aspect_ratio=aspect_ratio),
                ),
            )
            for part in response.candidates[0].content.parts:
                if part.inline_data is not None:
                    img = Image.open(BytesIO(part.inline_data.data))
                    print(f"  -> Success with {model_name} ({img.size[0]}x{img.size[1]})")
                    return img
            raise RuntimeError(f"No image returned by {model_name}")
        except Exception as e:
            print(f"  -> {model_name} failed: {e}")
            last_err = e
    raise RuntimeError(f"All image models failed. Last error: {last_err}")


def main():
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        print("ERROR: GEMINI_API_KEY is not set.")
        sys.exit(1)

    client = genai.Client(api_key=api_key)

    sheet_path = ASSETS_DIR / "character_sheet.png"
    if not sheet_path.exists():
        print("[1/4] Generating Character Reference Sheet (Rohan)...")
        sheet_prompt = (
            f"{STYLE_BIBLE} Character turnaround & expression sheet for {CHARACTER_LOCK} "
            "Show 4 distinct waist-up poses of the EXACT SAME character arranged neatly side-by-side "
            "on a dark slate blueprint grid background: "
            "1) surprised intrigued expression holding a finger up, "
            "2) confident explaining pose gesturing right, "
            "3) skeptical thinking pose with hand on chin, "
            "4) triumphant smiling pose with arms crossed."
        )
        sheet_img = generate_with_fallback(client, [sheet_prompt], aspect_ratio="16:9")
        sheet_img.save(sheet_path)
        print(f"Saved {sheet_path}")
    else:
        print(f"[1/4] Reusing existing {sheet_path}")
        sheet_img = Image.open(sheet_path)

    for idx, (filename, prompt) in enumerate(SCENES, start=2):
        out_path = ASSETS_DIR / filename
        if out_path.exists():
            print(f"[{idx}/4] Reusing existing {out_path}")
            continue
        print(f"[{idx}/4] Generating {filename} (locked to character_sheet.png)...")
        img = generate_with_fallback(
            client,
            [
                sheet_img,
                "Maintain 100% character consistency (same face, glasses, beard, hair, navy hoodie, comic ink style) "
                "with the character shown in the reference sheet above.\n\n" + prompt,
            ],
            aspect_ratio="16:9",
        )
        img.save(out_path)
        print(f"Saved {out_path}")

    print("All 4 comic assets generated successfully!")


if __name__ == "__main__":
    main()
