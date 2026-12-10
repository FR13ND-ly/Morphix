# Morphix — serviciul Python local

`app.py` expune parserul din `interpreter.py`, inferența NN L11 din `predictor.py` și
catalogul de rețele din `networks.py` (rulare, antrenare, ștergere).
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

Modelele pre-antrenate sunt în `experiments/results/` (`game-of-life`, `diffusion`,
`universal/*`, `networks/*`); arhiva finală le include, iar reantrenarea este explicată
în `experiments/README.md`. O rețea al cărei model lipsește apare în catalog cu
`missing: true`. Rețelele antrenate din aplicație se salvează în `ai-service/trained/`
(sau în directorul din `MORPHIX_TRAINED_DIR`). Inferența și antrenarea folosesc CPU.
Instalarea dependențelor necesită internet; execuția aplicației este locală.

- `GET /health`: `{ "status": "ok", "mode": "local-parser" }`. Nu verifică modelele NN opționale.
- `POST /interpret`: `{ "description": "Tipuri: gol, viu; Regula: dacă este gol, devine viu" }`.
  Returnează `ready`, `needs_clarification` sau `unsupported`.
- `POST /predict`: `{ "automaton": ..., "world": ..., "steps": 10 }`.
  Returnează `{ "model": "L11 game-of-life", "world": ... }`.
  Numai definițiile originale GoL și difuzie sunt acceptate, maximum 50 de pași
  și 200000 de celule × pași. Modificarea regulilor face comparația indisponibilă.
- `GET /networks`: catalogul, universalele întâi, apoi cele dedicate și cele antrenate.
- `POST /rollout`: `{ "network": "life-like", "grid": [[0, 1]], "border": 0, "steps": 10,
  "from": 0, "seed": 1, "rule": {"family": "life-like", "birth": [3], "survival": [2, 3]} }`.
  Generațiile rețelei, fiecare din răspunsul ei anterior; `rule` doar pentru universale,
  `seed` pentru regulile cu probabilități. Maximum 1000 de pași și 1.000.000 celule × pași.
- `POST /train`: numele, tipurile, marginea, amprenta, tabelul regulii și generațiile
  simulatorului (trimise de backend, cel mult 16 MiB). Pornește antrenarea în fundal și
  întoarce lucrarea; 409 dacă o altă antrenare rulează. O regulă poate avea mai multe rețele; a doua cu același
  nume primește sufixul `-2`.
- `GET /train/{id}`: faza (`data`, `training`, `verification`, `done`), epoca și
  vecinătățile corecte; `DELETE /train/{id}` o anulează.
- `DELETE /networks/{id}`: șterge o rețea antrenată în aplicație (422 pentru cele
  pre-antrenate).

`table_network.py` este rețeaua pentru o regulă dată ca tabel de vecinătăți (tipul celulei
și al vecinilor → următorul tip, cu șansa lui); `value_network.py` este rețeaua Sandpile.
Le folosesc atât antrenarea din aplicație, cât și `experiments/dedicated.py`.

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

Fără PyTorch, testele de inferență și antrenare sunt omise; parserul și HTTP rămân
testabile. `test_networks.py` antrenează o rețea mică într-un director temporar.
Testele HTTP folosesc un port liber și nu modifică serviciile deja pornite.
