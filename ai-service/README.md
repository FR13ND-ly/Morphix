# Morphix — serviciul Python local

`app.py` expune parserul din `interpreter.py` și inferența NN din `predictor.py`.
Nu apelează API-uri externe, LLM-uri sau agenți conversaționali, nici online, nici offline.

Din rădăcina proiectului, pentru parser (doar biblioteca standard Python):

```powershell
python ai-service/app.py
```

Pentru parser și comparația cu modelele NN L11:

```powershell
python -m venv experiments/.venv
./experiments/.venv/Scripts/python.exe -m pip install -r experiments/requirements.txt
./experiments/.venv/Scripts/python.exe ai-service/app.py
```

Modelele trebuie să existe în `experiments/results/game-of-life/model.pt` și
`experiments/results/diffusion/model.pt`. Arhiva finală le include. Reantrenarea
este explicată în `experiments/README.md`. Inferența folosește exclusiv CPU.
Instalarea dependențelor necesită internet; execuția aplicației este locală.

- `GET /health`: `{ "status": "ok", "mode": "local-parser" }`. Nu verifică modelele NN opționale.
- `POST /interpret`: `{ "description": "Tipuri: gol, viu; Regula: dacă este gol, devine viu" }`.
  Returnează `ready`, `needs_clarification` sau `unsupported`.
- `POST /predict`: `{ "automaton": ..., "world": ..., "steps": 10 }`.
  Returnează `{ "model": "L11 game-of-life", "world": ... }`.
  Numai definițiile originale GoL și difuzie sunt acceptate, maximum 50 de pași
  și 200000 de celule × pași. Modificarea regulilor face comparația indisponibilă.

Parserul este determinist și acceptă un **limbaj natural controlat**, cu câmpuri
și fraze documentate. Creează reguli pentru tipuri noi; nu este doar un selector
al celor patru exemple. Nu interpretează orice formulare liberă. Un text necunoscut
primește clarificări, fără înlocuire silențioasă cu un automat implicit.
Ghidul complet, sintaxa și exemplele sunt în [README-ul proiectului](../README.md).

Port implicit 8000, schimbabil prin `--host 127.0.0.1 --port 8001`.
Rust folosește `INTERPRETATION_URL=http://127.0.0.1:8000/interpret`, timeout 10s.
Adresa `/predict` este derivată în același director URL ca `/interpret`.

Cererile au maximum 256 KiB și necesită `Content-Length` și `application/json`.
Erori: 400 JSON incorect, 411 fără lungime, 413 corp prea mare, 415 alt tip de
conținut, 422 structură/parametri incorecți, 503 model/dependențe NN indisponibile.
Descrierile au maximum 20000 de caractere, 128 de propoziții, 64 de reguli,
32 de offseturi, buget de cel mult 512 de noduri și adâncime 16. Expresiile
aritmetice sunt compilate din AST cu o listă explicită de operații permise;
textul utilizatorului nu este executat prin `eval`.

Teste, din directorul `ai-service`:

```powershell
../experiments/.venv/Scripts/python.exe -m unittest -v
```

Fără PyTorch, numai testul de inferență este omis; parserul și HTTP rămân testabile.
Testele HTTP folosesc un port liber și nu modifică serviciile deja pornite.
