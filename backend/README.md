# Axiom Cortex - Backend

FastAPI + senkron SQLAlchemy + PostgreSQL + Alembic.

## Yerel kurulum

`backend` klasöründe, sanal ortam aktifken:

```
pip install -r requirements.txt
alembic upgrade head
python -m uvicorn app.main:app
```

`backend/.env` (Git'e girmez): `DATABASE_URL` ve en az 32 karakter rastgele
`AUTH_SECRET_KEY`. Anahtar üretmek için:
`python -c "import secrets; print(secrets.token_urlsafe(48))"`.
İsteğe bağlı: `AUTH_ACCESS_TOKEN_TTL_MINUTES` (15), `AUTH_REFRESH_TOKEN_TTL_DAYS` (14).
Şablon: `.env.example`.

## Kimlik doğrulama

`POST /auth/register`, `/auth/login`, `/auth/refresh`, `/auth/logout`, `GET /auth/me`.
`/memories...` için `Authorization: Bearer <access_token>` gerekir. `/health` herkese açık.
Dokümantasyon: `http://127.0.0.1:8000/docs`.

Şifreler Argon2id; refresh token veritabanında yalnızca hash. Sınırlar: hız sınırı yok,
çıkıştan sonra access token süresi bitene kadar geçerli, 409 e-postanın kayıtlı olduğunu
belli eder, e-posta doğrulama ve şifre sıfırlama yok.

## MCP sunucusu (Claude Desktop)

`mcp_server/` backend'e HTTP ile bağlanan yerel stdio sunucusudur; veritabanına erişmez.
Tek araç: `search_memory(query, limit=5, en çok 10)`.

- Çıktı: `count`, `truncated`, `note`, `results[]` (`content`, `type`, `status`,
  `confidence`, `last_observed_at`, `sources[]`).
- Yalnızca `CONFIRMED` anılar döner.
- Arama anlamsal değil: önce sorgunun tamamı, sonra en fazla 5 anahtar kelime
  (her biri en yeni 50 eşleşme).
- Dönen metin Claude'a, yani Anthropic'e gider.
- Backend adresi: `AXIOM_BASE_URL` (varsayılan `http://127.0.0.1:8000`).

### Giriş

Backend çalışırken `/docs` sayfasından hesap aç, sonra:

```
python run_mcp.py login
python run_mcp.py status
```

Şifre saklanmaz. Yalnızca refresh token Windows Kimlik Bilgisi Yöneticisi'ne
(`axiom-cortex-mcp`) yazılır. Çıkış: `python run_mcp.py logout`.
Elle sunucu başlatma: `python run_mcp.py serve` (Claude Desktop bunu kendisi yapar).
Deneme anısı: `python scripts/seed_demo_memory.py`.

### Claude Desktop yapılandırması

Settings > Developer > Edit Config. Varsa diğer ayarları koru:

```json
{
  "mcpServers": {
    "axiom-cortex": {
      "command": "C:\\dev\\axiomcortex\\backend\\.venv\\Scripts\\python.exe",
      "args": ["C:\\dev\\axiomcortex\\backend\\run_mcp.py"]
    }
  }
}
```

Sistem tepsisinden Claude'dan çık, yeniden aç. Araç listesinde `search_memory` görünmeli.

### Sorun giderme

- Araç görünmüyor: Store/MSIX kurulumu şu dosyayı okuyabilir:
  `%LOCALAPPDATA%\Packages\Claude_pzs8sxrjxfjjc\LocalCache\Roaming\Claude\claude_desktop_config.json`
- Sunucu "failed": `%APPDATA%\Claude\logs\mcp-server-axiom-cortex.log`
- "Not logged in": `python run_mcp.py login`
- "Cannot reach the backend": uvicorn çalışmıyor.
- Boş sonuç: `CONFIRMED` anı yok ya da kelimeler içerikte geçmiyor.

- Claude-Data: some installs read %LOCALAPPDATA%/Claude-Data/claude_pzs8sxrjxfjjc/claude_desktop_config.json

## Test veritabanı

Testler yalnızca `TEST_DATABASE_URL` (ortam ya da `backend/.env.test`) ile çalışır;
geliştirme veritabanından farklı olmalı ve adı `test` içermeli.

```
CREATE ROLE axiomcortex_test LOGIN;
\password axiomcortex_test
CREATE DATABASE axiomcortex_test OWNER axiomcortex_test;
```

```
python scripts/migrate_test_db.py
pytest -q
```