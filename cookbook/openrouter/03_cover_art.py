"""Make a cover from a saved frame and the words spoken around it."""
import argparse

import orkit
import uoink_lib as library


def cover_request(args):
    pin = library.moment(args.item, args.at, args.cues)
    frame = library.frame_for(args.item, args.frame, pin["seconds"])
    quote = library.quote(pin)
    lettering = "Add a short title drawn from the quote." if args.with_text else "Do not add text or lettering."
    prompt = ("Turn the reference frame into a striking 16:9 cover image. Keep the subject and framing of "
              f"the reference recognizable. Remove any on-screen labels. {lettering}\n"
              f"What is being said at this moment: {quote}")
    return {"prompt": prompt, "input_references": [orkit.image_ref(frame)], "aspect_ratio": "16:9",
            "response_format": "b64_json"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    library.source_args(parser, frame=True)
    parser.add_argument("--with-text", action="store_true", help="allow a title in the image")
    parser.add_argument("--model", default=orkit.DEFAULTS["image_model"])
    args = parser.parse_args()
    out = orkit.OUT / "03"
    body = {"model": args.model, **cover_request(args)}
    (out / "cover.response.json").unlink(missing_ok=True)  # old runs saved the provider URL here
    prompt = out / "prompt.txt"
    orkit.save(prompt, body["prompt"] + "\n")
    image, _, _ = orkit.api("POST", "/images", body, recipe="03", model=args.model, output=prompt)
    target = orkit.save_image(out / "cover", orkit.image_bytes(image))
    print(target, orkit.money((image.get("usage") or {}).get("cost")))


if __name__ == "__main__":
    orkit.run(main)
