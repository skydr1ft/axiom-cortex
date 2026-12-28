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
Araçlar aşağıda "Anı kaydetme ve inceleme" bölümünde.

- `search_memory(query, limit=5, en çok 10)` çıktısı: `count`, `truncated`, `note`, `results[]` (`id`, `content`, `type`, `status`,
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

Sistem tepsisinden Claude'dan çık, yeniden aç. Araç listesinde 7 araç görünmeli.

### Sorun giderme

- Araç görünmüyor: Store/MSIX kurulumu şu dosyayı okuyabilir:
  `%LOCALAPPDATA%\Packages\Claude_pzs8sxrjxfjjc\LocalCache\Roaming\Claude\claude_desktop_config.json`
- Sunucu "failed": `%APPDATA%\Claude\logs\mcp-server-axiom-cortex.log`
- "Not logged in": `python run_mcp.py login`
- "Cannot reach the backend": uvicorn çalışmıyor.
- Boş sonuç: `CONFIRMED` anı yok ya da kelimeler içerikte geçmiyor.

- Claude-Data: some installs read %LOCALAPPDATA%/Claude-Data/claude_pzs8sxrjxfjjc/claude_desktop_config.json

## Anı kaydetme ve inceleme

### Yaşam döngüsü

| İşlem | Geçiş | Aramada görünür mü |
|---|---|---|
| Kaydet / düzeltme öner | yeni `CANDIDATE` | Hayır |
| Onayla | `CANDIDATE` -> `CONFIRMED` (düzeltmeyse eskisi `SUPERSEDED`) | Evet |
| Reddet | `CANDIDATE` -> `ARCHIVED` | Hayır |
| Unut | `CONFIRMED`/`CANDIDATE` -> `ARCHIVED` | Hayır |

**Unutmak silmek değildir.** Kayıt ve geçmişi veritabanında kalır (`GET /memories`
ile hâlâ görülebilir), yalnızca kullanılmaz. Kalıcı silme özelliği yoktur.

### MCP araçları ve API

| Araç | Girdi | API |
|---|---|---|
| `create_memory` | `content` (1-1000), `category?`, `context?` | `POST /memories` |
| `list_memory_candidates` | `limit?` (10, en çok 20) | `GET /memory-candidates` |
| `confirm_memory` | `memory_id`, `resolve_conflict?` | `POST /memories/{id}/confirm` |
| `reject_memory` | `memory_id` | `POST /memories/{id}/reject` |
| `propose_memory_update` | `memory_id`, `proposed_content`, `reason?` | `POST /memories/{id}/update-proposals` |
| `forget_memory` | `memory_id` | `POST /memories/{id}/forget` |

Yazma yanıtı: `memory` (`id`, `content`, `type`, `status`, `confidence`,
`created_at`, `update_of_id`), `message`, `related_confirmed`. Aday listesi ayrıca
`replaces`, `stale`, `conflicts_with`, `related`, `context`, `provider` içerir.
Durum hataları 409, bulunamayan ya da başkasına ait kayıt 404, geçersiz ya da
gizli bilgi içeren metin 422 döner.

### Örnek (Claude Desktop)

1. "Şunu hatırla: kahveyi sütsüz içerim." -> aday oluşur.
2. "Bekleyen anılarımı listele." -> "Onaylıyorum." -> aranabilir olur.
3. "Artık sütlü içiyorum, düzelt." -> öneri oluşur; onaylayınca eskisi `SUPERSEDED`.
4. "Kahve bilgisini unut." -> arşivlenir.

### Çakışma

Yalnızca kesin durum çakışma sayılır: aynı anıyı değiştiren iki veya daha fazla
bekleyen öneri. Onay için kullanıcının seçim yapması gerekir (`resolve_conflict=true`);
diğer öneriler reddedilir. Farklı içerikli anılar kendiliğinden çelişki sayılmaz;
`related` listesi yalnızca kelime benzerliği ipucudur.

### Sınırlar

- Gizli bilgi filtresi kalıp eşleştirmesidir, her sırrı yakalayamaz.
- `provider`/`capture_method` istemcinin beyanıdır. Konuşma/mesaj kimliği saklanmaz.
- Onay kararı Claude üzerinden verilir: `confirm_memory` ve `forget_memory` için
  Claude Desktop'ta "her zaman izin ver" seçme.

## Güven puanı ve süreli bilgiler

Sohbetten çıkarılan 0.60, "hatırla" denilen 0.80, onaylanan 0.95; aynı bilgi başka
bir sohbette tekrar geçerse +0.10 (en çok 0.99). Puan zamanla düşmez. Her değişiklik
geçmişe yazılır.

Bir anıya `changes_on` + `then_content` verilebilir. Tarih geçince, sıradaki
`search_memory` çağrısında (`POST /memory-maintenance`) eski anı `SUPERSEDED` olur,
yenisi 0.50 puanla ve `estimated` işaretiyle eklenir. Doğruysa `confirm_memory`,
yanlışsa `propose_memory_update` kullanılır. Bekleyen düzeltme varsa değişiklik
uygulanmaz. Sınır: ayrı bir anı olarak söylenen çelişkili bilgi planı iptal etmez.

## Çelişkiler

Kaydetme ve çıkarma yanıtlarındaki `related_confirmed` listesini kullanıcının yapay
zekâsı okur; çelişen varsa `flag_conflict` (`POST /memories/{id}/conflicts`) çağırır.
Aday onaylanınca eski anı `SUPERSEDED` olur; `keep_both=true` ile ikisi de kalır.
Çelişki beklerken eski anının zamanlanmış güncellemesi uygulanmaz.
Sınır: ortak kelime kökü olmayan çelişkiler listede çıkmayabilir.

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