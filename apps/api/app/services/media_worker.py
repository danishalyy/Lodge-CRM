"""Isolated validation only: never executes PDF actions, scripts or external links."""

import io, json, resource, sys, warnings

resource.setrlimit(resource.RLIMIT_AS, (512 * 1024 * 1024, 512 * 1024 * 1024))
resource.setrlimit(resource.RLIMIT_CPU, (10, 10))
MAX = 25_000_000


def check(data, mime):
    if not data or len(data) > MAX:
        raise ValueError("size")
    if mime == "application/pdf":
        from pypdf import PdfReader

        if not data.startswith(b"%PDF-"):
            raise ValueError("format")
        pdf = PdfReader(io.BytesIO(data), strict=True)
        if pdf.is_encrypted or len(pdf.pages) > 100:
            raise ValueError("pdf")
        forbidden = {
            "/JS",
            "/JavaScript",
            "/OpenAction",
            "/AA",
            "/Launch",
            "/EmbeddedFiles",
            "/EmbeddedFile",
            "/RichMedia",
            "/XFA",
            "/SubmitForm",
            "/ImportData",
        }
        seen = set()
        visited = 0

        def visit(value, depth=0):
            nonlocal visited
            visited += 1
            if visited > 20000 or depth > 40:
                raise ValueError("complexity")
            ref = (getattr(value, "idnum", None), getattr(value, "generation", None))
            if ref[0] is not None:
                if ref in seen:
                    return
                seen.add(ref)
                value = value.get_object()
            if isinstance(value, dict):
                if forbidden.intersection(map(str, value.keys())):
                    raise ValueError("active content")
                if (
                    str(value.get("/S", "")) in forbidden
                    or str(value.get("/Type", "")) in forbidden
                ):
                    raise ValueError("active content")
                for child in value.values():
                    visit(child, depth + 1)
            elif isinstance(value, (list, tuple)):
                for child in value:
                    visit(child, depth + 1)

        visit(pdf.trailer)
        for page in pdf.pages:
            contents = page.get_contents()
            if contents and len(contents.get_data()) > 2_000_000:
                raise ValueError("stream")
        return
    from PIL import Image
    import pillow_heif

    pillow_heif.register_heif_opener()
    allowed = {
        "image/jpeg": {"JPEG"},
        "image/png": {"PNG"},
        "image/webp": {"WEBP"},
        "image/heic": {"HEIF"},
        "image/heif": {"HEIF"},
    }
    Image.MAX_IMAGE_PIXELS = 32_000_000
    with warnings.catch_warnings():
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        with Image.open(io.BytesIO(data)) as image:
            if (
                image.format not in allowed.get(mime, set())
                or image.width * image.height > 32_000_000
                or getattr(image, "n_frames", 1) != 1
            ):
                raise ValueError("format/dimensions")
            image.verify()
        with Image.open(io.BytesIO(data)) as image:
            image.load()


if __name__ == "__main__":
    try:
        check(sys.stdin.buffer.read(MAX + 1), sys.argv[1])
        sys.stdout.write('{"verified":true}')
    except Exception:
        raise SystemExit(1)
