"""QR code generation for payment addresses."""

from __future__ import annotations

from io import BytesIO

import qrcode


def make_qr_png(data: str) -> bytes:
    img = qrcode.make(data)
    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()
