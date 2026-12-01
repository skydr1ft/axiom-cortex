"""
Read-only Memory API icin gecici "current user" dependency'si
(PHASE 1 - TASK 14).

ONEMLI: Bu bir AUTHENTICATION SISTEMI DEGILDIR. Proje, PHASE 1 - TASK
14 itibariyla hicbir authentication katmanina sahip degil. Bu
dependency, cagiranin gonderdigi `X-User-Id` header'ini okur, bir
UUID olarak parse eder ve read-only endpoint'lerde user isolation
amaciyla "mevcut kullanici" olarak kullanir.

Bu, yalnizca lokal gelistirme ve test amacli bir yer tutucudur (
placeholder). Gercek bir deployment bunun yerine, kullanici kimligini
DOGRULANMIS bir credential'dan (orn. OAuth2, JWT, session cookie)
turetsin GERCEK bir authentication/session mekanizmasi kullanmalidir.
Istemcinin kendi gonderdigi bir header'a kimlik olarak guvenmek GUVENLI
DEGILDIR ve production'da asla kullanilmamalidir.
"""

from __future__ import annotations

import uuid

from fastapi import Header


def get_current_user_id(
    x_user_id: uuid.UUID = Header(
        ...,
        alias="X-User-Id",
        description=(
            "GECICI yer tutucu: dogrulanmis kullanici kimligi degil, "
            "istemcinin gonderdigi ham bir header degeri. Gercek "
            "authentication icin bkz. modul docstring'i."
        ),
    ),
) -> uuid.UUID:
    """
    X-User-Id header'ini UUID olarak dondurur. Header eksik veya
    gecersiz formatta ise FastAPI/Pydantic bunu otomatik olarak 422
    ile reddeder (herhangi bir zorunlu parametre gibi).
    """
    return x_user_id