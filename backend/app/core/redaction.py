"""
Masks secrets in raw conversation text BEFORE it is stored (TASK 23).

Only the secret itself is replaced, so the sentence stays readable. This is
pattern matching: it catches common shapes, not every possible secret.
"""

from __future__ import annotations

import re

MASK = "[gizlendi]"

_I = re.IGNORECASE

# The whole match is a secret.
_WHOLE = [
    re.compile(
        r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)",
        re.DOTALL,
    ),
    re.compile(r"\bsk-[A-Za-z0-9_\-]{16,}"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{30,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_\-]{30,}"),
    re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{10,}"),
    re.compile(r"\beyJ[A-Za-z0-9_\-]{10,500}\.[A-Za-z0-9_\-]{10,4000}\.[A-Za-z0-9_\-]*"),
]

_LABEL = (
    r"(?:password|passwd|parola|şifre|sifre|api[ _\-]?key|secret[ _\-]?key|"
    r"client[ _\-]?secret|access[ _\-]?token|refresh[ _\-]?token|recovery code|"
    r"kurtarma kodu)\w{0,20}"
)
# A value that looks like a secret rather than an ordinary word.
_STRONG = r"(?=[^\s\"'`,;]{0,200}[0-9!@#$%^&*])[^\s\"'`,;]{4,}"

# Group "keep" stays, group "value" is replaced.
_PARTIAL = [
    # scheme://user:PASSWORD@host
    re.compile(r"(?P<keep>\b[a-z][a-z0-9+.\-]{1,30}://[^/\s:@]{0,200}:)(?P<value>[^/\s@]{1,200})(?=@)", _I),
    re.compile(r"(?P<keep>\bBearer\s+)(?P<value>[A-Za-z0-9._~+/\-]{20,}=*)", _I),
    # DB_PASSWORD=..., AUTH_SECRET_KEY = "..."
    re.compile(
        r"(?P<keep>\b[A-Za-z0-9_]{0,60}(?:PASSWORD|PASSWD|SECRET|TOKEN|API_?KEY)"
        r"[A-Za-z0-9_]{0,30}[\"']?\s{0,5}=\s{0,5}[\"']?)(?P<value>[^\s\"'`,;]{4,})", _I),
    # password: x, "api_key": "x"
    re.compile(
        rf"(?P<keep>\b{_LABEL}[\"']?\s{{0,5}}[=:]\s{{0,5}}[\"']?)(?P<value>[^\s\"'`,;]{{4,}})", _I),
    re.compile(rf"(?P<keep>\b(?:token|secret)[\"']?\s{{0,5}}[=:]\s{{0,5}}[\"']?)(?P<value>(?=[A-Za-z_\-]{{0,200}}\d)[^\s\"'`,;]{{8,}})", _I),
    # "my password is x1!", "şifrem 123456"
    re.compile(rf"(?P<keep>\b{_LABEL}\s{{1,5}}(?:(?:is|=)\s{{1,5}})?)(?P<value>{_STRONG})", _I),
    re.compile(r"(?P<keep>\bpin(?: code| kodu\w{0,5})?\s{0,5}(?:=|:|\bis\b)?\s{0,5})(?P<value>\d{4,8}\b)", _I),
]


def redact(text: str) -> str:
    for pattern in _WHOLE:
        text = pattern.sub(MASK, text)
    for pattern in _PARTIAL:
        text = pattern.sub(
            lambda m: m.group(0) if m.group("value").startswith("[gizlendi")
            else m.group("keep") + MASK,
            text,
        )
    return text