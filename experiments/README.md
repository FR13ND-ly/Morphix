# Morphix — dataset și experiment pentru L11

Experimentul prezice următoarea generație în Game of Life. Datele sunt produse de
motorul Rust al aplicației, iar modelul se antrenează separat în Python, pe CPU.
Nu este necesar să pornești serverele, Angular sau serviciul Python de interpretare.

## Fișiere

| Fișier | Responsabilitate |
| --- | --- |
| `../backend/src/bin/export_dataset.rs` | Citește definiția Game of Life existentă, generează lumi și exportă generațiile folosind simulatorul real. |
| `train.py` | Încarcă datele, antrenează CNN-ul, alege modelul după validare, evaluează testul și produce raportul. |
| `predict.py` | Încarcă modelul salvat și arată predicția unei tranziții din setul de test, fără antrenare. |
| `evaluate.py` | Compară predicția la un pas cu evoluția autonomă pe mai mulți pași și verifică dimensiuni noi. |
| `run_experiments.py` | Repetă experimentul pentru trei seed-uri și produce un raport cu medii și deviații standard. |
| `diffusion.py` | Învață temperaturi continue prin regresie și măsoară erorile pe un pas și pe evoluția autonomă. |
| `test_diffusion.py` | Verifică temperaturile, normalizarea, frontiera circulară, metricile în °C și predicțiile continue. |
| `package.py` | Creează arhiva L11 cu surse, date și rezultate și verifică fiecare fișier prin SHA-256. |
| `export_interactions.py` | Exportă mesajele publice dintr-o singură conversație Codex, în HTML și JSON. |
| `test_export_interactions.py` | Verifică filtrarea mesajelor, păstrarea codului lung și afișarea sigură a textelor în HTML. |
| `test_train.py` | Verifică perechile, separarea simulărilor, datele invalide, metricile și salvarea/reîncărcarea modelului. |
| `../backend/src/bin/export_questions.rs` | Generează lumi Game of Life și răspunsurile analizorului exact la cele 5 întrebări, pentru N fix. |
| `questions.py` | Din generația 0, prezice regimul la N, numărul de celule vii și generația repetiției; compară cu trei metode simple. |
| `horizon.py` | Salt peste k pași (t → t+k) pentru Game of Life și Rule 30, plus predicția coloanei centrale Rule 30. |
| `test_questions.py` | Verifică datasetul de întrebări, simetriile, metricile, saltul peste k pași și coloana centrală. |
| `universal.py` | O singură rețea pentru o familie de reguli: primește grila și regula ca biți (B/S sau codul Wolfram). Modelul folosit de aplicație. |
| `test_universal.py` | Verifică biții regulilor, încărcarea datasetului pe reguli, verificarea pe toate vecinătățile și salvarea modelelor. |
| `dedicated.py` | Câte o rețea pentru o regulă din descrierile gata (Brian's Brain, automat ciclic, cristal, Sandpile, incendiu, SIR), învățată numai din generațiile simulatorului. |
| `networks/*.json` | Automatele pe care parserul le face din aceste descrieri; `export_dataset --definition` le rulează. |
| `test_dedicated.py` | Verifică faptul că descrierile gata din aplicație dau exact regulile învățate și descrierea rețelei Sandpile. |
| `requirements.txt` | Versiunile bibliotecilor folosite în experiment, cu PyTorch pentru CPU. |

## Rulare din rădăcina proiectului

Ai nevoie de Rust și Python 3.14 pe Windows. Aceasta este configurația folosită la
verificare. Comenzile de mai jos sunt pentru PowerShell; dacă `python` indică altă
versiune, folosește executabilul Python 3.14 instalat pe calculator.

```powershell
python -m venv experiments/.venv
./experiments/.venv/Scripts/python.exe -m pip install -r experiments/requirements.txt

cargo run --manifest-path backend/Cargo.toml --bin export_dataset

./experiments/.venv/Scripts/python.exe experiments/train.py
```

Generatorul produce `experiments/data/game-of-life.jsonl` cu setările implicite:

- 200 de simulări independente, cu seed-uri 42–241;
- grile 20 × 20, exterior fix cu celule moarte;
- 50 de tranziții și 51 de stări pentru fiecare simulare;
- densități inițiale 10%, 20%, 30%, 40%, 50%, distribuite ciclic pe simulări;
- 10.000 de perechi de generații consecutive;
- 140 de simulări pentru antrenare, 30 pentru validare și 30 pentru testare.

Opțiunile sunt explicate prin `cargo run --manifest-path backend/Cargo.toml --bin
export_dataset -- --help`. Exemplu pentru alt dataset:

```powershell
cargo run --manifest-path backend/Cargo.toml --bin export_dataset -- --output experiments/data/another-run.jsonl --simulations 100 --steps 30 --seed 1000
./experiments/.venv/Scripts/python.exe experiments/train.py --dataset experiments/data/another-run.jsonl --output experiments/results/another-run --epochs 30
```

Fișierul dataset și directorul de rezultate trebuie să fie noi, pentru a evita
înlocuirea accidentală a unui experiment. Pentru o nouă rulare, schimbă `--output`.
Directorul de rezultate poate fi schimbat fără să regenerezi datasetul.
Fișierele generate și mediul virtual sunt ignorate de Git; pentru predare, păstrează
separat datasetul și directorul de rezultate sau regenerează-le prin aceste comenzi.

## Structura datelor

Formatul este JSON Lines: prima linie conține metadatele și definiția automatului;
fiecare linie următoare conține o simulare completă:

```text
metadata: automat, dimensiuni, seed inițial, pași, distribuții, numărul de simulări pe set
simulation: simulation_id, seed, split, initial_density, generations
```

`generations` este o listă de matrice cu valori 0 (mort) și 1 (viu). Loaderul formează
`X = generations[:-1]` și `Y = generations[1:]`. Astfel, nicio pereche nu traversează
granița dintre simulări și nu salvăm de două ori aceeași stare intermediară.

Separarea se face prin amestecarea reproductibilă a ID-urilor simulărilor, nu a
perechilor individuale. Toate generațiile unei simulări rămân în același set.
Seed-urile sunt distincte între seturi. Numărul simulărilor de antrenare și validare
este rotunjit în jos la 70%, respectiv 15%; restul intră în test.

## Ce învață modelul

Intrarea are forma `[batch, 1, rows, columns]`. CNN-ul are trei convoluții:

```text
Grila curentă
    → Conv 3×3, 32 canale → ReLU
    → Conv 1×1, 32 canale → ReLU
    → Conv 1×1, 1 canal
    → probabilitatea ca fiecare celulă să fie vie la pasul următor
```

Convoluția 3×3 vede celula și cei opt vecini; padding-ul cu zero corespunde
exteriorului mort din definiția automatului. Celelalte două straturi combină
informația locală. Regulile Game of Life nu sunt scrise în rețea și nu sunt apelate
la predicție. Modelul are 1.409 parametri antrenabili.

La antrenare se folosesc logits și `BCEWithLogitsLoss`; un logit >= 0 înseamnă o
predicție de celulă vie. Setările implicite sunt Adam, learning rate 0.003, batch
64, 30 de epoci și seed 42. Checkpoint-ul este ales după cel mai mic loss de
validare, apoi se evaluează setul de test. Testul nu alege epoca sau pragul.

## Ce obții

În `experiments/results/game-of-life/`:

| Fișier | Conținut |
| --- | --- |
| `report.md` | Raport cu datele, metoda, rezultatele, comparațiile și limitele experimentului. |
| `dataset-summary.json` | Numărul de exemple, proporția celulelor vii și perechile cu/fără schimbări. |
| `metrics.json` | Acuratețe pe celule, precision/recall/F1 pentru celule vii, grile complet corecte și matricea de confuzie. |
| `history.csv` | Loss de antrenare/validare și performanța de validare pentru fiecare epocă. |
| `training.png` | Graficul evoluției antrenării. |
| `predictions.png` | Intrare, rezultat Rust, predicție și erori pentru simulări nevăzute. |
| `model.pt` | Parametrii celui mai bun model, setările și metadatele datasetului. |

Comparăm CNN-ul cu două metode simple: grila rămâne neschimbată, respectiv toate
celulele devin moarte. Acuratețea singură poate ascunde greșeli când predomină
celulele moarte, de aceea raportăm și F1, plus rezultatele pe perechile în care
starea corectă se schimbă. Cele patru exemple vizuale sunt selectate după ordine
și schimbarea stării, fără a folosi calitatea predicției.

Raportul include SHA-256 al datasetului, versiunile bibliotecilor și setările.
Seed-urile și operațiile deterministe ajută reproducerea pe același mediu CPU;
rezultatele identice nu sunt garantate între versiuni sau platforme diferite.

## Verificare

```powershell
cargo test --manifest-path backend/Cargo.toml --bin export_dataset --bin export_questions
./experiments/.venv/Scripts/python.exe -m unittest discover -s experiments -v
```

Testele Rust compară răspunsurile exportate cu un replay independent, verifică
Rule 30 cu tabelul regulii și coloana centrală cu OEIS A051023.

## Evaluare extinsă: 50 de pași, dimensiuni noi, trei seed-uri

După generarea datasetului inițial, o singură comandă pregătește seria:

```powershell
./experiments/.venv/Scripts/python.exe experiments/run_experiments.py
```

Scriptul face următoarele:

1. Verifică datasetul 20 × 20 și pregătește prin generatorul Rust două dataseturi
   suplimentare: 10 × 10 cu seed-uri 10.000–10.199 și 40 × 40 cu seed-uri
   20.000–20.199. Fiecare conține 200 de simulări a câte 50 de tranziții. Numai
   cele 30 de simulări de test din fiecare sunt folosite la evaluare.
2. Antrenează aceeași rețea pe datasetul 20 × 20 pentru seed-urile 42, 123 și 2026.
   Distribuția datelor, split-urile, cele 30 de epoci și ceilalți parametri rămân
   identici. Seed-ul schimbă inițializarea parametrilor și ordinea batch-urilor.
3. Refolosește rularea inițială pentru seed 42 dacă hash-ul datasetului și toate
   setările coincid. Acest lucru este indicat explicit în raport. În lipsa unei
   rulări compatibile, o antrenează din nou într-un director nou.
4. Evaluează fiecare model pe toate cele trei dimensiuni, atât la un pas, cât și
   autonom pe 50 de pași. Pentru dimensiunile noi nu se face reantrenare.
5. Salvează mediile și deviațiile standard între cele trei antrenări, metricile
   fiecărui pas și prima eroare observată în fiecare simulare.

Diferența dintre cele două evaluări este:

```text
Un pas:  generația Rust t → NN → predicția pentru t+1

Autonom: lumea inițială → NN → predicția 1 → NN → predicția 2 → … → predicția 50
```

În varianta autonomă, grilele prezise sunt binare, cu același prag folosit la
evaluarea inițială. Generațiile Rust nu sunt date rețelei după pasul inițial.
Ele sunt folosite numai pentru măsurarea erorilor.

Rezultatele sunt în `results/extended/`:

| Fișier/director | Ce arată |
| --- | --- |
| `report.md` | Protocolul, cele trei antrenări, rezultate medie ± deviație standard și limitele experimentului. |
| `summary.json` | Toate metricile, setările și proveniența checkpoint-urilor. |
| `comparison.png` | Acuratețea pe fiecare pas, pentru trei seed-uri și trei dimensiuni. |
| `seed-123/`, `seed-2026/` | Modelele, antrenarea și rapoartele rulărilor noi. |
| `evaluations/seed-N/SIZE/metrics.json` | Predicția la un pas, evoluția autonomă, prima eroare și simulările complet corecte. |
| `evaluations/seed-N/SIZE/steps.csv` | Metricile pentru fiecare pas. |
| `evaluations/seed-N/SIZE/rollout.png` | Acuratețea, F1 și proporția grilelor complet corecte în timp. |
| `evaluations/seed-N/SIZE/rollout-example.png` | Evoluția Rust, NN și erorile primei simulări de test, la pașii 0, 1, 5, 10, 25 și 50. |

Media și deviația standard sunt calculate între seed-urile de antrenare; nu sunt
intervale de încredere și nu garantează comportamentul oricărui model. Configurații
identice pot apărea natural în rulări diferite. Separarea pe simulări nu elimină
acest lucru. Interpretăm împreună acuratețea, F1 și grilele complet corecte.

Pentru repetarea întregii serii, alege un director nou:

```powershell
./experiments/.venv/Scripts/python.exe experiments/run_experiments.py --output experiments/results/extended-again
```

Pentru evaluarea unui singur checkpoint, fără antrenare:

```powershell
./experiments/.venv/Scripts/python.exe experiments/evaluate.py --checkpoint experiments/results/game-of-life/model.pt --dataset experiments/data/game-of-life-40x40.jsonl --output experiments/results/rollout-40x40 --steps 50
```

`evaluate.py` verifică păstrarea aceluiași automat și a aceleiași frontiere. Pentru
dataseturi noi refuză seed-uri care se suprapun cu datasetul original. `--steps`
trebuie să fie disponibil în generațiile salvate. Dataseturile pentru dimensiuni
noi sunt verificate înainte de refolosire. Pentru o serie cu alte setări poți
alege un alt `--data-dir`; fișierele existente nu sunt suprascrise.

Seria extinsă a fost executată cu setările implicite: 90 de simulări de test
(30 pentru fiecare dimensiune), evaluate de fiecare dintre cele trei modele.
În total, cele 270 de traiectorii autonome au produs 13.500 de generații fără
celule greșite. Acuratețea și F1, inclusiv la pasul 50, au fost 1.0 pentru toate
modelele și dimensiunile; deviația standard între cele trei seed-uri a fost 0.
Acesta este rezultatul cazurilor evaluate pentru Game of Life.

Raportul acestei serii este în [results/extended/report.md](results/extended/report.md).
Setul Python conține 37 de teste care au trecut (28 în L11, plus 9 pentru
experimentele suplimentare), inclusiv verificarea că evoluția
autonomă folosește predicțiile precedente și că datele pentru dimensiuni noi
au seed-uri separate.

## Al doilea experiment: difuzie cu valori continue

Game of Life este o problemă de clasificare binară. În difuzie, intrarea și ținta
sunt matrice de temperaturi reale, între 0 și 100 °C. Folosim definiția existentă
`backend/examples/diffusion.json`: fiecare celulă preia media dintre propria
temperatură și temperaturile celor patru vecini, cu frontieră circulară.

Din rădăcina proiectului:

```powershell
cargo run --manifest-path backend/Cargo.toml --bin export_dataset -- --automaton diffusion --seed 30000
./experiments/.venv/Scripts/python.exe experiments/diffusion.py
```

Generatorul păstrează implicit Game of Life. Cu `--automaton diffusion` produce
`data/diffusion.jsonl`: 200 de simulări 20 × 20, câte 50 de tranziții, cu aceeași
separare 70% / 15% / 15% pe simulări. Inițializările alternează între temperaturi
uniform aleatorii 0–100 și puncte calde pe fundal rece: 90% celule la 0, 10% cu
temperaturi aleatorii 50–100. Valorile sunt produse de simulator și salvate ca
numere reale. Seed-urile acestei rulări sunt 30.000–30.199.

Modelul are un singur strat convoluțional circular 3×3, fără bias: numai nouă
coeficienți antrenabili. Alegerea corespunde regulii liniare. Nu setăm coeficienții
la valorile corecte; rețeaua îi învață din generațiile Rust. Nu aplicăm praguri,
rotunjiri sau limitarea artificială a temperaturilor prezise.

Antrenăm 30 de epoci cu seed 42, Adam și MSE. Împărțim temperaturile la 100 pentru
antrenare, apoi raportăm MAE/RMSE/eroarea maximă în °C și MSE în °C². Learning rate
pornește de la 0.01 și scade de zece ori la fiecare 10 epoci. Cel mai bun model
este ales numai după loss-ul de validare.

Raportul compară rețeaua cu păstrarea grilei și cu temperatura medie a intrării.
Separă prima tranziție de restul datelor, deoarece difuzia netezește generațiile
târzii. Evaluăm și 50 de pași autonomi, deriva temperaturii medii și eventuale
valori prezise în afara intervalului fizic.

În `results/diffusion/` se salvează `model.pt`, `metrics.json`, `history.csv`,
`steps.csv`, `report.md`, `training-and-rollout.png` și `heatmaps.png`.
Acest experiment este separat de cele trei antrenări Game of Life și folosește
o singură antrenare. Pentru repetare, alege un alt `--output`.

Temperatura este o proprietate suplimentară a celulei: generatorul numără atât
starea, cât și proprietatea în bugetul de istoric. De exemplu, 40 × 40 cu 50 de
tranziții depășește bugetul existent; 20 × 20 cu 50 de tranziții se încadrează.

Documentație: [MSELoss](https://docs.pytorch.org/docs/2.15/generated/torch.nn.MSELoss.html),
[Conv2d și padding circular](https://docs.pytorch.org/docs/2.15/generated/torch.nn.Conv2d.html).

Rularea inițială a ales checkpoint-ul din epoca 8. Pe test, MAE la un pas a fost
aproximativ 0,0000008 °C; după 50 de pași autonomi, MAE a fost 0,0000022 °C.
Pentru comparație, păstrarea lumii inițiale a avut MAE de 18,13 °C la pasul 50,
iar predicția temperaturii medii a avut MAE de 0,79 °C. Nu au apărut temperaturi
prezise în afara intervalului 0–100 °C. Rezultatele acestei rulări și kernelul
învățat sunt în [results/diffusion/report.md](results/diffusion/report.md).

## Experimente suplimentare: întrebări, salt peste k pași, Rule 30

Primele experimente învață **un pas**. Întrebările din proiect privesc însă evoluția
pe N pași. Aceste trei experimente măsoară cât de departe poate „vedea” o rețea.
Etichetele vin tot din motorul Rust: simulatorul pentru stări și
`backend::analysis::analyze` (același cod ca `POST /simulations/{id}/analyze`) pentru
răspunsuri.

Din rădăcina proiectului:

```powershell
cargo build --release --manifest-path backend/Cargo.toml --bin export_questions --bin export_dataset
./backend/target/release/export_questions.exe
./backend/target/release/export_dataset.exe --automaton rule-30 --simulations 2000 --steps 64 --seed 60000
./backend/target/release/export_dataset.exe --automaton rule-30-center --steps 10000 --seed 0
./experiments/.venv/Scripts/python.exe experiments/questions.py --threads 8
./experiments/.venv/Scripts/python.exe experiments/horizon.py --threads 8
```

| Dataset | Conținut |
| --- | --- |
| `data/game-of-life-questions.jsonl` | 12.000 lumi 16 × 16, exterior mort, densități 10–50%, seed-uri 50.000–61.999. Pentru fiecare: grila inițială, regimul și textul celor 5 întrebări cu răspunsurile exacte pentru N = 100 (starea la N, stabilizarea, apariția lumii goale, numărul de celule vii, ciclul). 70/15/15 pe lumi. |
| `data/rule-30.jsonl` | 2.000 simulări Rule 30, un rând de 64 celule, exterior mort, 64 de pași, seed-uri 60.000–61.999. |
| `data/rule-30-center.jsonl` | Coloana centrală Rule 30 pornind de la o singură celulă vie: 10.001 biți, lățime 2·10.000+1, deci marginea nu o influențează. Testul Rust o compară cu OEIS A051023. |

Generarea de întrebări rulează pe toate nucleele (aproximativ 45 s în mediul
folosit). Fișierele existente nu sunt suprascrise; alege alt `--output`.

### Întrebări din starea inițială (`questions.py`)

Rețeaua vede numai generația 0 și estimează simultan: regimul (dispare / stabilă /
oscilează / nestabilizată până la N), numărul de celule vii la N și generația în
care începe repetiția. CNN-ul are convoluții dilatate (câmp receptiv mai mare decât
grila), medie și maxim global și trei ieșiri; folosește rotiri/oglindiri, valide
pentru Game of Life pe grilă pătrată. Comparații: MLP pe 18 statistici locale,
tabel pe densitate și clasa majoritară.

Rezultat pe cele 1.800 lumi de test (o rulare, seed 42):

| Metodă | Regim corect | Macro-F1 | „Dispare?” | MAE celule vii | MAE generația repetiției |
| --- | ---: | ---: | ---: | ---: | ---: |
| CNN | 50,1% | 0,277 | 91,8% | 6,96 | 17,0 |
| Statistici locale + MLP | 48,8% | 0,273 | 89,4% | 7,01 | 16,8 |
| Tabel pe densitate | 47,5% | 0,161 | 89,9% | 7,32 | 17,5 |
| Clasa majoritară | 47,5% | 0,161 | 89,9% | 7,85 | 22,7 |

Rețeaua depășește puțin metodele simple, dar nu recunoaște oscilațiile (recall 0%)
și nici lumile nestabilizate. Acesta este un rezultat negativ, util: după 100 de
pași, structuri îndepărtate interacționează, iar răspunsul depinde de toată
evoluția. De aceea aplicația răspunde la întrebări prin replay exact, iar NN-ul
rămâne o estimare. Detalii: [results/questions/report.md](results/questions/report.md).

### Salt peste k pași (`horizon.py`)

O rețea cu k blocuri 3×3 are exact câmpul receptiv necesar pentru t → t+k
(2k+1 celule). Măsurăm acuratețea pe celule, pe celulele care se schimbă și pe
grile complet corecte, față de „grila neschimbată”.

Rezultate pe test (o rulare, seed 42, 20 de epoci pentru fiecare k):

| k | GoL: celule corecte | GoL: grile complet corecte | GoL: grilă neschimbată | Rule 30: celule corecte | Rule 30: grile complet corecte | Rule 30: grilă neschimbată |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 100% | 100% | 90,1% | 100% | 100% | 59,6% |
| 2 | 100% | 100% | 87,2% | 100% | 100% | 59,8% |
| 4 | 90,5% | 12,1% | 85,0% | 100% | 100% | 60,2% |
| 8 | 90,2% | 11,8% | 83,5% | 98,8% | 51,6% | 58,9% |
| 16 | — | — | — | 62,9% | 0% | 57,3% |

Regula locală se învață complet la k = 1 pentru ambele automate. Game of Life
rămâne exact până la k = 2, apoi cade brusc: la k = 4 doar 12% dintre grile sunt
complet corecte, iar pe celulele care se schimbă acuratețea este 61%. Rule 30
(3 vecini, un singur rând) rezistă până la k = 4 și aproape la k = 8; la k = 16
rețeaua este doar puțin peste „grila neschimbată”. Spațiul configurațiilor din
câmpul receptiv crește exponențial cu k, iar rețeaua trebuie să compună regula
de k ori. Raport: [results/horizon/report.md](results/horizon/report.md).

Rularea completă a durat aproximativ 9 ore pe CPU în mediul folosit (cel mai mult
Rule 30 la k = 16). Pentru o verificare rapidă: `--gol-k 1 2 --rule-k 1 2 4
--epochs 5 --output experiments/results/horizon-quick`.

### Rule 30: coloana centrală

Coloana centrală Rule 30 este folosită ca generator pseudo-aleator și face
obiectul [Rule 30 Prize](https://www.rule30prize.org/). Un MLP primește ultimii 32
de biți și prezice următorul; datele sunt împărțite în blocuri contigue 70/15/15.
Comparăm cu clasa majoritară și cu „repetă bitul anterior”.

| Metodă | Acuratețe pe test (1.496 biți) |
| --- | ---: |
| MLP pe ultimii 32 de biți | 51,8% |
| Clasa majoritară | 48,6% |
| Bitul anterior | 49,1% |

Coloana are 50,3% biți de 1. MLP-ul ajunge la 50,8% și pe antrenare: nu găsește
o regularitate. Diferența față de 50% pe 1.496 biți este de ordinul erorii
statistice (aproximativ ±1,3%). Contrastul cu tabelul de mai sus este rezultatul
principal: aceeași regulă, văzută local (stânga, centru, dreapta), se învață 100%,
dar trecutul coloanei centrale singur nu ajunge pentru bitul următor. Este un
rezultat empiric, nu o demonstrație.

## Rețeaua universală: regula ca intrare (`universal.py`)

Rețelele de mai sus învață o singură regulă. Aici rețeaua primește, lângă grilă, și
regula, scrisă ca biți:

- **life-like**: 18 biți. Primii 9 spun dacă o celulă moartă se naște cu 0…8 vecini vii,
  ultimii 9 dacă o celulă vie supraviețuiește. Game of Life (B3/S23) este
  `000100000 001100000`. Sunt 2^18 = 262.144 de reguli.
- **elementary**: 8 biți, starea următoare pentru vecinătățile 111, 110, …, 000 ale unui
  rând. Rule 30 este `00011110`. Sunt 256 de reguli.

```powershell
cargo build --release --manifest-path backend/Cargo.toml --bin export_dataset
./backend/target/release/export_dataset.exe --automaton life-like --simulations 10000 --steps 4 --rows 16 --columns 16 --seed 70000
./backend/target/release/export_dataset.exe --automaton elementary --simulations 2560 --steps 16 --seed 80000
./experiments/.venv/Scripts/python.exe experiments/universal.py
```

| Dataset | Conținut |
| --- | --- |
| `data/life-like.jsonl` | 10.000 de simulări 16 × 16, 4 pași, fiecare cu altă regulă B/S, scrisă în limbajul Morphix și rulată de simulator. Densități 5–95%, ca să apară toate numerele de vecini. Cele 8 reguli cunoscute (Game of Life, HighLife, Seeds, Day & Night, Maze, Replicator, Life without death, 2x2) apar doar în test, câte 10 simulări; restul regulilor sunt împărțite 70/15/15. |
| `data/elementary.jsonl` | Toate cele 256 de reguli elementare, câte 10 simulări de 64 de celule și 16 pași. Rule 30, 54, 90, 110, 150 și 184 apar doar în test; celelalte 250 de reguli sunt împărțite 70/15/15, cu toate simulările unei reguli în aceeași parte. |

Rețeaua: o convoluție 3 × 3 (1 × 3 pe rând) cu 64 de canale și două straturi 1 × 1;
biții regulii intră, printr-un strat liniar, în primele două straturi, la fel pentru
fiecare celulă. Câmpul receptiv este exact vecinătatea regulii, deci pe orice grilă
răspunsul e decis de cele 512 (sau 8) vecinătăți. De aceea verificăm, pentru **fiecare**
regulă a familiei, toate vecinătățile: ce trece verificarea e exact pe orice grilă și
pe oricâte generații.

Rezultat (o rulare, seed 42, CPU):

| Familie | Parametri | Reguli în antrenare | Reguli exacte pe toate vecinătățile | Din care nevăzute la antrenare |
| --- | ---: | ---: | ---: | ---: |
| life-like | 7,169 | 6,944 | 262,144 / 262,144 | 255,200 |
| elementary | 5,505 | 175 | 256 / 256 | 81 |

Toate regulile cunoscute, ținute doar în test, au 0 celule diferite față de simulator și
0 pe 200 de generații pornite din generația 0, cu rețeaua hrănită doar cu propriile
predicții. Rețeaua n-a memorat reguli: le citește din biți. Raport:
[results/universal/report.md](results/universal/report.md).

În aplicație, backend-ul află biții oricărei reguli cu două tipuri de celule, fără să
interpreteze definiția: rulează simulatorul un pas pe fiecare vecinătate, apoi verifică
regula găsită pe lumi aleatoare. Regulile cu mai multe tipuri, cu probabilități sau pe
valori numerice nu intră în aceste familii; pentru ele sunt rețelele dedicate.

## Rețele dedicate: o regulă, învățată din generații (`dedicated.py`)

Pentru fiecare regulă de mai jos, scriptul:

1. dă descrierea din aplicație parserului și salvează automatul în `networks/<id>.json`;
2. rulează `export_dataset --definition networks/<id>.json`: simulatorul pornește din
   400 de lumi aleatoare 16 × 16 (amestecuri diferite de tipuri) și scrie 10 generații
   din fiecare în `data/networks/<id>.jsonl`, împărțite 70/15/15 pe simulări. Exportul
   scrie și tabelul regulii (citit tot prin simulator), dar rețeaua nu îl vede;
3. antrenează rețeaua pe perechile (t, t+1) din antrenare și validare, apoi o verifică
   pe **toate** vecinătățile tabelului și pe generațiile de test.

```powershell
./experiments/.venv/Scripts/python.exe experiments/dedicated.py
./experiments/.venv/Scripts/python.exe experiments/dedicated.py --networks sandpile --overwrite
```

Rețeaua (`ai-service/table_network.py`) vede tipul celulei și al vecinilor (one-hot) și
dă probabilitatea fiecărui tip următor: două straturi ascunse de 64. Fără probabilități
în regulă, contează fiecare vecinătate văzută o dată; cu probabilități, fiecare tranziție
(așa se învață șansele), cu weight decay ca vecinătățile asemănătoare să primească șanse
asemănătoare. Se păstrează epoca cea mai bună pe tot tabelul. Sandpile nu are tipuri, ci
boabe (0–1000): rețeaua ei (`ai-service/value_network.py`) citește boabele celulei și ale
celor 4 vecini cu o rețea mică pentru celulă și una comună pentru vecini și dă schimbarea,
rotunjită la boabe întregi.

| Rețea | Parametri | Vecinătăți verificate | Corecte | Văzute la antrenare | Epoci | Generații de test |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| Brian's Brain | 6.147 | 19.683 | 19.683 | 17.964 | 3 | 100% celule |
| Automat ciclic (4 stări) | 6.788 | 262.144 | 262.144 | 77.343 | 6 | 100% celule |
| Creștere de cristal | 4.994 | 32 | 32 | 32 | 1 | 100% celule |
| Sandpile (0–20 boabe) | 642 | 4.084.101 | 4.084.101 | 218.460 | 14 | 100% celule |
| Incendiu (cu probabilități) | 5.379 | 243 | 243 (șanse la ≤ 0,05) | 243 | 4 | pierdere 0,0472 față de 0,0456 a regulii |
| Epidemie SIR (cu probabilități) | 6.147 | 19.683 | 19.683 (șanse la ≤ 0,05) | 18.053 | 9 | pierdere 0,1150 față de 0,1137 a regulii |

Automatul ciclic e exact și pe cele 184.801 vecinătăți pe care nu le-a întâlnit niciodată.
La regulile cu probabilități nicio rețea nu poate ghici celula exactă: pierderea pe test e
comparată cu a regulii însăși, care e minimul posibil. O rulare durează câteva secunde
(Sandpile, 82 s) pe CPU; rapoartele sunt în `results/networks/<id>/report.md`.

Aplicația găsește aceste rețele după amprenta tabelului regulii, nu după nume, și
antrenează la cerere, cu același cod, rețele pentru reguli noi (README-ul proiectului).

## Demonstrație cu modelul salvat

După antrenare, din rădăcina proiectului:

```powershell
./experiments/.venv/Scripts/python.exe experiments/predict.py
```

Comanda încarcă `results/game-of-life/model.pt` și prezice generația următoare
pentru prima simulare din setul de test. Folosește doar grila curentă ca intrare;
generația corectă din dataset este folosită după predicție, pentru comparație.

Deschide `experiments/results/demo/prediction.png`. Cele patru panouri arată
grila curentă, rezultatul Rust, predicția rețelei și diferențele. În
`prediction.json` sunt salvate aceleași grile, probabilitățile, seed-ul,
generația, checkpoint-ul folosit și metricile.

Poți schimba exemplul sau generația:

```powershell
./experiments/.venv/Scripts/python.exe experiments/predict.py --simulation-id 8 --generation 10
```

ID-ul 8 face parte din test în datasetul implicit. Generațiile de intrare sunt
0–49, iar predicțiile sunt pentru generațiile 1–50. Pentru alt dataset, alege
un ID cu `split: "test"` din fișierul JSONL. Scriptul refuză simulările din
antrenare sau validare, generațiile inexistente și metadatele diferite de cele
din checkpoint. Opțiunile `--checkpoint`, `--dataset` și `--output` permit
alegerea altei rulări.

La repetare se înlocuiesc doar `prediction.png` și `prediction.json` din directorul
demo ales. Pentru a păstra mai multe comparații, schimbă `--output`.

Fluxul demonstrației:

```text
model.pt → rețeaua cu parametrii învățați
                         ↑
dataset, generația t → predicție pentru t+1
                         ↓
            comparație cu t+1 produs de Rust
                         ↓
                 imagine + metrici
```

## Pachet pentru predarea L11

Pachetul de predare se construiește din rădăcina proiectului, după rularea experimentelor:

```powershell
./experiments/.venv/Scripts/python.exe experiments/package.py
```

Arhiva `experiments/deliverables/morphix-l11.zip` include sursele backendului Rust,
inclusiv migrarea necesară compilării, sursele experimentelor Python, cele patru
dataseturi, modelele, rapoartele și imaginile. La extragere, începe cu
`morphix-l11/README-L11.txt`. Nu trebuie pornite serverele sau interfața pentru L11.

Pachetul conține un manifest cu SHA-256 pentru fiecare fișier. Scriptul verifică
potrivirea dataseturilor cu rapoartele și recitește arhiva pentru verificarea
conținutului. Mediul virtual, cache-ul, baza de date și configurațiile locale nu
sunt incluse. Arhiva și datele generate sunt ignorate de Git, dar există pe disc.

Conversațiile cu asistenții sunt cerute separat de proiect. Pentru o conversație
Codex al cărei fișier local JSONL îl cunoști, poți crea exportul astfel:

```powershell
./experiments/.venv/Scripts/python.exe experiments/export_interactions.py --session "C:/path/to/rollout-conversation.jsonl"
```

Se salvează `experiments/interactions/conversation.html` și `conversation.json`.
Scriptul citește numai conversația indicată și exportă mesajele utilizatorului,
răspunsurile publice ale asistentului și imaginile atașate care sunt disponibile.
Păstrează integral textele, inclusiv codul lung și sintaxa Markdown. HTML-ul se
poate deschide offline și tratează codul ca text, fără a-l executa.

Exportul este un instantaneu până la momentul salvării. Conversația poate continua;
repetarea comenzii actualizează cele două fișiere. Metadatele arată numărul de
mesaje și momentul exportului. Sunt preluate numai evenimentele publice de mesaj,
fără rezultatele instrumentelor sau alte date interne ale sesiunii.

Formatul citit este cel verificat pentru această conversație locală Codex.
Alte conversații sau alți asistenți se exportă separat. Exporturile sunt ignorate
de Git, dar sunt incluse explicit în pachet prin `--interactions`:

```powershell
./experiments/.venv/Scripts/python.exe experiments/package.py --output experiments/deliverables/morphix-l11-with-interactions.zip --interactions experiments/interactions/conversation.html experiments/interactions/conversation.json
```

Poți furniza mai multe fișiere după `--interactions`. Pentru a reconstrui un pachet
fără a înlocui unul existent, alege un alt `--output`.

## Ce poți prezenta la L11

1. Cum sunt generate etichetele de simulatorul Rust și cum este împărțit datasetul.
2. O pereche de generații și ce trebuie să prezică rețeaua.
3. Arhitectura mică, graficul antrenării și epoca aleasă prin validare.
4. Rezultatele pe test, comparațiile cu metodele simple și exemple de predicții.
5. Raportul extins: predicții pe 50 de pași, dimensiuni noi și consistența între
   trei antrenări. Limitele includ un singur automat și configurații repetate
   posibile între simulări.

Pentru o demonstrație de aproximativ cinci minute:

- **Primul minut:** explici că Rust produce generațiile corecte, iar rețeaua învață
  relația dintre două generații consecutive. Arăți o matrice cu valori 0 și 1.
- **Al doilea minut:** prezinți cele 200 de simulări și împărțirea pe simulări
  întregi. Generațiile vecine ale aceleiași rulări nu ajung în seturi diferite.
- **Al treilea minut:** explici că fereastra 3×3 vede celula și vecinii, apoi arăți
  graficul loss-ului și alegerea epocii după validare.
- **Al patrulea minut:** rulezi `predict.py`, deschizi imaginea și compari cele
  patru panouri. Apoi arăți evoluția autonomă din raportul extins, în care modelul
  folosește exclusiv propriile stări după generația inițială.
- **Ultimul minut:** arăți comparațiile cu cele două metode simple din raport,
  explici de ce urmărim și F1 și precizezi limitele experimentului.

Acest experiment acoperă datasetul de generații și NN-ul din L11, independent de
server. Pe branch-ul final, parserul local este în `ai-service/interpreter.py`,
analiza exactă în `backend/src/analysis.rs`, iar `ai-service/predictor.py` permite
compararea acestor modele cu simulatorul, din interfață, fără agenți externi.

## Rezultatul rulării inițiale

Cu datasetul și setările implicite, modelul ales la epoca 30 a prezis corect toate
cele 1.500 de grile de test (600.000 de celule), cu F1 pentru celule vii de 1.0000.
În test, 1.357 de perechi își schimbă starea; și pe acest subset predicțiile au fost
corecte. Antrenarea și evaluarea au durat aproximativ 33 de secunde pe CPU în mediul
folosit. Aceste rezultate descriu această rulare, fără o garanție pentru alte date.

| Metodă | Acuratețe pe celule | F1 celule vii | Grile complet corecte |
| --- | ---: | ---: | ---: |
| CNN | 100.00% | 1.0000 | 100.00% |
| Grilă neschimbată | 90.11% | 0.6122 | 9.53% |
| Toate celulele moarte | 87.52% | 0.0000 | 3.20% |

Raportul și graficele acestei rulări sunt în `results/game-of-life/`.
Datasetul are SHA-256 `8ebff6b8e906c8b4ede5bbb991f21c78b7aec03242a567e2b1c6b1dfa3a53b82`.

Documentație: [Conv2d](https://docs.pytorch.org/docs/stable/generated/torch.nn.Conv2d.html),
[BCEWithLogitsLoss](https://docs.pytorch.org/docs/stable/generated/torch.nn.BCEWithLogitsLoss.html),
[reproductibilitate](https://docs.pytorch.org/docs/stable/notes/randomness.html),
[instalare PyTorch](https://docs.pytorch.org/get-started/locally/).
