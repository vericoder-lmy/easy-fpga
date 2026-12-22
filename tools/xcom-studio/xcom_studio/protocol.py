"""Protocol utilities: HEX conversion, checksums/CRCs, and multi-format waveform parsing."""

import re
from typing import Dict, List, Optional, Tuple


def parse_hex_string(text: str) -> bytes:
    """Parse flexible hex strings like 'AA 55 01 02', '0xAA, 0x55', or 'AA5501' into bytes."""
    cleaned = re.sub(r"0[xX]", "", text)
    cleaned = re.sub(r"[\s,;:\-_]+", "", cleaned)
    if not cleaned:
        return b""
    if len(cleaned) % 2 != 0:
        raise ValueError(f"HEX 字节长度必须为偶数（当前 {len(cleaned)} 位）")
    try:
        return bytes.fromhex(cleaned)
    except ValueError as exc:
        raise ValueError(f"包含非法 HEX 字符: {exc}") from exc


def format_hex_bytes(data: bytes) -> str:
    """Format bytes as uppercase space-separated hex string."""
    return " ".join(f"{b:02X}" for b in data)


def format_ascii_safe(data: bytes, encoding: str = "utf-8") -> str:
    """Decode bytes safely for terminal display."""
    return data.decode(encoding, errors="replace")


def format_mixed_dump(data: bytes, width: int = 16) -> str:
    """Format bytes in classic HEX + ASCII side-by-side dump."""
    lines: List[str] = []
    for i in range(0, len(data), width):
        chunk = data[i : i + width]
        hex_part = " ".join(f"{b:02X}" for b in chunk).ljust(width * 3 - 1)
        ascii_part = "".join(chr(b) if 32 <= b <= 126 else "." for b in chunk)
        lines.append(f"{hex_part}  |  {ascii_part}")
    return "\n".join(lines)


def crc16_modbus(data: bytes) -> bytes:
    """Compute CRC-16/MODBUS (little-endian: low byte first, high byte second)."""
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            if crc & 0x0001:
                crc = (crc >> 1) ^ 0xA001
            else:
                crc >>= 1
    return bytes([crc & 0xFF, (crc >> 8) & 0xFF])


def crc8_maxim(data: bytes) -> bytes:
    """Compute CRC-8/MAXIM (polynomial 0x31 reflected 0x8C)."""
    crc = 0x00
    for byte in data:
        crc ^= byte
        for _ in range(8):
            if crc & 0x01:
                crc = (crc >> 1) ^ 0x8C
            else:
                crc >>= 1
    return bytes([crc & 0xFF])


def checksum_sum8(data: bytes) -> bytes:
    """Compute 8-bit modular sum checksum."""
    return bytes([sum(data) & 0xFF])


def checksum_xor8(data: bytes) -> bytes:
    """Compute 8-bit XOR checksum."""
    acc = 0
    for b in data:
        acc ^= b
    return bytes([acc & 0xFF])


CHECKSUM_METHODS = {
    "None": lambda d: b"",
    "CRC16-Modbus": crc16_modbus,
    "CRC8-Maxim": crc8_maxim,
    "SUM8": checksum_sum8,
    "XOR8": checksum_xor8,
}


def append_checksum(data: bytes, method: str) -> bytes:
    fn = CHECKSUM_METHODS.get(method)
    if fn is None or not data:
        return data
    return data + fn(data)


# Regex for key:value or key=value pairs (supports Chinese/ASCII keys and scientific notation)
_KV_PATTERN = re.compile(
    r"([A-Za-z_][\w\-\.]*)\s*[:=]\s*([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)"
)
_NUM_PATTERN = re.compile(r"^[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?$")


def parse_waveform_line(line: str) -> Optional[Dict[str, float]]:
    """
    Parse a single serial text line into {channel_name: float_value}.

    Supported formats (VOFA+ FireWater compatible + common embedded formats):
    1. Key-value pairs:
       "temp:25.4, hum:60.2, pwm:45"
       "ax=0.12 ay=-0.04 az=9.81"
       "DATA: ch0=1.23, ch1=4.56"
    2. VOFA+ FireWater with prefix:
       "d:1.2,3.4,5.6" or "samples: 12.5, 24.1"
    3. Pure CSV / whitespace-separated numbers:
       "1.23, 4.56, -7.89"
       "100 200 300"
    """
    s = line.strip()
    if not s:
        return None

    # Remove optional bracketed log timestamps like [12:34:56.789]
    s = re.sub(r"^\[[\d:\.\-\s]+\]\s*", "", s)

    # Check VOFA+ FireWater single prefix format "prefix: v1, v2, v3"
    if ":" in s:
        head, tail = s.split(":", 1)
        if re.fullmatch(r"[A-Za-z_][\w\-]*", head.strip()):
            parts = [p.strip() for p in re.split(r"[,;\s]+", tail.strip()) if p.strip()]
            if len(parts) >= 2 and all(_NUM_PATTERN.match(p) for p in parts):
                return {f"CH{i + 1}": float(v) for i, v in enumerate(parts)}

    # Check key:value / key=value pairs
    kv_matches = _KV_PATTERN.findall(s)
    if kv_matches:
        result: Dict[str, float] = {}
        for key, val in kv_matches:
            # Skip timestamps or hex-like prefixes accidentally matched
            if key.lower() in ("rx", "tx", "hex", "len", "ms"):
                continue
            try:
                result[key] = float(val)
            except ValueError:
                pass
        if result:
            return result

    # Check pure CSV / space-separated numeric tuple
    tokens = [t.strip() for t in re.split(r"[,;\t\s]+", s) if t.strip()]
    if tokens and all(_NUM_PATTERN.match(tok) for tok in tokens):
        return {f"CH{i + 1}": float(tok) for i, tok in enumerate(tokens)}

    return None


def parse_line_ending(label: str) -> bytes:
    mapping = {
        "无 (None)": b"",
        "CRLF (\\r\\n)": b"\r\n",
        "LF (\\n)": b"\n",
        "CR (\\r)": b"\r",
    }
    return mapping.get(label, b"")
