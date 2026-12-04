# morphix — serviciul Python de test

Acesta este un serviciu provizoriu pentru verificarea legăturii cu backendul Rust.
Orice descriere validă primește același exemplu Game of Life, cu inițializare
aleatorie de ponderi 7:3. Răspunsul și mesajul de pornire precizează explicit că
descrierea nu este încă interpretată. Funcția `interpret()` va fi înlocuită ulterior
cu implementarea modelului propriu.

Folosește biblioteca standard Python, fără instalarea unor pachete suplimentare.
Exemplul este citit din `backend/examples/game-of-life.json`, în același proiect.

Din directorul `ai-service`:

```powershell
python app.py
```

Adresa implicită este `http://127.0.0.1:8000`. Se poate schimba cu
`python app.py --host 127.0.0.1 --port 8001`.

- `GET /health`: răspunde cu `{ "status": "ok", "mode": "mock" }`.
- `POST /interpret`: primește numai `{ "description": "text" }` și întoarce
  `status`, `summary`, `automaton`, `initialization` conform contractului Rust.

Descrierile goale sau structurile incorecte primesc 422, JSON-ul incorect 400,
alte tipuri de conținut 415 și cererile peste 256 KiB 413. Este necesar un
`Content-Length`, trimis automat de clientul Rust.

Backendul Rust folosește implicit
`INTERPRETATION_URL=http://127.0.0.1:8000/interpret`, cu
`INTERPRETATION_TIMEOUT_SECONDS=10`. Aceste variabile se pot seta în mediul
backendului sau în fișierul său `.env`.

Pentru a verifica legătura, cu ambele servicii pornite:

```powershell
$body = @{ description = 'Un exemplu pentru verificarea conexiunii' } | ConvertTo-Json
Invoke-RestMethod -Method Post `
    -Uri 'http://127.0.0.1:3000/automata/interpret' `
    -ContentType 'application/json; charset=utf-8' -Body $body
```

Testele pornesc un server separat pe un port liber:

```powershell
python -m unittest -v
```
