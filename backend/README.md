# Axiom Cortex - Backend

FastAPI + senkron SQLAlchemy + PostgreSQL + Alembic.

## Yerel kurulum

Hepsi `backend` klasöründe, sanal ortam aktifken:

```
pip install -r requirements.txt
```

### Ortam dosyaları (ikisi de Git'e girmez)

`backend/.env` (geliştirme):

```
DATABASE_URL=postgresql+psycopg://KULLANICI:SIFRE@localhost:5432/VERITABANI
AUTH_SECRET_KEY=<en az 32 karakter rastgele>
```

Anahtar üretmek için (çıktıyı yalnızca `.env`'e yapıştır, kimseyle paylaşma):

```
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Ek ayarlar (isteğe bağlı): `AUTH_ACCESS_TOKEN_TTL_MINUTES` (varsayılan 15, 1-60),
`AUTH_REFRESH_TOKEN_TTL_DAYS` (varsayılan 14, 1-90).

`AUTH_SECRET_KEY` yoksa ya da 32 karakterden kısaysa uygulama **başlamaz**.
Güvensiz bir varsayılan yoktur. Şablon için `.env.example`'a bak.

### Veritabanı şeması

```
alembic upgrade head
```

## Kimlik doğrulama

| Endpoint | Açıklama |
|---|---|
| `POST /auth/register` | E-posta + şifre (en az 10 karakter). 201 + güvenli profil, tekrar eden e-posta 409. |
| `POST /auth/login` | `access_token` (JWT, varsayılan 15 dk) ve `refresh_token`. Hatalı giriş her zaman aynı 401. |
| `POST /auth/refresh` | Refresh token'ı döndürür ve eskisini iptal eder (rotasyon). İptal edilmiş token tekrar kullanılırsa tüm oturum iptal edilir. |
| `POST /auth/logout` | Verilen refresh token'ın oturumunu iptal eder. Her zaman 204. |
| `GET /auth/me` | Bearer token sahibinin profili. |

Memory endpoint'leri (`/memories...`) `Authorization: Bearer <access_token>` ister.
`X-User-Id` artık hiçbir şekilde kimlik sayılmaz. `/health` herkese açıktır.

Hızlı deneme (PowerShell). Şifre komut geçmişine yazılır, geçici bir şifre kullan:

```
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/auth/register -ContentType "application/json" -Body '{"email":"deneme@example.com","password":"GECICI_SIFRE_10+"}'
$t = Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/auth/login -ContentType "application/json" -Body '{"email":"deneme@example.com","password":"GECICI_SIFRE_10+"}'
Invoke-RestMethod -Uri http://127.0.0.1:8000/memories -Headers @{ Authorization = "Bearer $($t.access_token)" }
```

Etkileşimli dokümantasyon: `http://127.0.0.1:8000/docs` ("Authorize" ile token girilebilir).

### Güvenlik özeti

- Şifreler Argon2id ile saklanır, loglanmaz, yanıtta dönmez.
- Access token: JWT, algoritma sabit HS256, issuer ve tür kontrol edilir; token'ın işaret ettiği kullanıcı hâlâ aktif olmalıdır.
- Refresh token: rastgele opak değer, veritabanında yalnızca SHA-256 hash'i tutulur.
- 422 yanıtları reddedilen girdiyi geri yazmaz.

### Bilinen sınırlar

- Giriş denemelerinde hız sınırı yok.
- Çıkış yapılan oturumun access token'ı süresi bitene kadar (en fazla 15 dk) geçerli kalır.
- `409` yanıtı, bir e-postanın kayıtlı olduğunu belli eder (kullanıcı numaralandırma).
- E-posta doğrulaması ve şifre sıfırlama yok.
- Aynı refresh token'ı aynı anda iki istekte kullanmak oturumu kapatır.

## Test veritabanı

Testler **asla** geliştirme veritabanına bağlanmaz ve `DATABASE_URL`'e geri düşmez.
`TEST_DATABASE_URL`, ortamdan ya da `backend/.env.test` dosyasından okunur ve şunlar
doğrulanmazsa oturum, hiçbir bağlantı açılmadan iptal edilir:

- ayarlanmış olmalı,
- host/port/veritabanı adı geliştirme veritabanıyla aynı olmamalı,
- veritabanı adı `test` içermeli.

Bir kerelik kurulum (`postgres` kullanıcısıyla `psql` içinde):

```
CREATE ROLE axiomcortex_test LOGIN;
\password axiomcortex_test
CREATE DATABASE axiomcortex_test OWNER axiomcortex_test;
```

`backend/.env.test`:

```
TEST_DATABASE_URL=postgresql+psycopg://axiomcortex_test:SIFRE@localhost:5432/axiomcortex_test
```

Şemayı yalnızca test veritabanına uygulamak için:

```
python scripts/migrate_test_db.py
```

Testler (her koşuda test veritabanındaki tablolar boşaltılır, oturum sonunda
sızan satır varsa hata verilir; testler rastgele bir `AUTH_SECRET_KEY` kullanır):

```
pytest -q
```

Test veritabanı güncel migration'da değilse oturum bunu söyleyerek iptal olur.
Yeni migration sonrası `python scripts/migrate_test_db.py` tekrar çalıştırılmalıdır.