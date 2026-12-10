# Morphix

Proiect CelLab: descrierea unui automat în cuvinte → validare → generarea lumii
→ simulare, salvare și vizualizare → întrebări despre evoluție.

Angular, Rust/Axum, SQLite și un serviciu Python local. Motorul este comun pentru
celule discrete, proprietăți numerice, reguli probabilistice și agenți mobili.
Parserul nu apelează agenți conversaționali. Modelele NN L11 sunt modele dedicate
predicției generațiilor; datele, experimentele și rapoartele lor sunt în `experiments/`.

## Instalare și pornire

Necesită Rust stable cu Cargo și compilatorul C++ pentru platforma folosită,
Node.js compatibil cu Angular din `frontend/package-lock.json`, npm și Python.
Mediul verificat: Windows, Python 3.14, Node 24.19.0, npm 11.17.0, Angular 22, Rust 1.99.1. Versiunile
dependențelor sunt fixate în Cargo.lock, package-lock.json și requirements.txt.
Verifică mediul cu `rustc --version`, `node --version`, `npm --version`, `python --version`.
Prima instalare descarcă dependențe; execuția aplicației nu folosește servicii externe.

Comenzile sunt pentru PowerShell, din rădăcina proiectului. Instalează frontendul:

```powershell
cd frontend
npm ci
cd ..
```

Terminal 1 — backend (creează automat baza SQLite și aplică migrările):

```powershell
cd backend
cargo run --locked
```

Terminal 2 — Python, parserul fără biblioteci suplimentare:

```powershell
python ai-service/app.py
```

Pentru rețelele neuronale afișate lângă simulator (și pentru antrenarea unora noi),
folosește în locul comenzii de mai sus:

```powershell
python -m venv experiments/.venv
./experiments/.venv/Scripts/python.exe -m pip install -r experiments/requirements.txt
./experiments/.venv/Scripts/python.exe ai-service/app.py
```

Arhiva finală include modelele antrenate și datele; nu trebuie reantrenate pentru
demonstrație. Dacă rulezi doar sursele din Git și lipsesc modelele, urmează
`experiments/README.md`. Lipsa modelelor nu împiedică simularea sau întrebările.

Terminal 3 — interfață:

```powershell
cd frontend
npm start
```

Deschide `http://localhost:4200`. Proxy-ul Angular trimite `/api` către backend.
Health: `http://127.0.0.1:3000/health` (text `ok`, verifică și SQLite) și
`http://127.0.0.1:8000/health` (JSON).

Configurația Rust se citește din mediu sau `backend/.env`, opțional. Implicit:
APP_ADDRESS=127.0.0.1:3000, DATABASE_URL=sqlite://cellab.db,
INTERPRETATION_URL=http://127.0.0.1:8000/interpret, INTERPRETATION_TIMEOUT_SECONDS=10.
Dacă schimbi porturile, actualizează și `frontend/proxy.conf.json`, respectiv
adresa serviciului Python în backend. Baza reală și `.env` nu sunt în arhivă.

## Utilizare

1. Din listă, deschide „Simulare nouă”. Introdu descrierea și apasă „Interpretează”,
   sau alege una dintre cele 12 „Descrieri gata de folosit” (Game of Life, HighLife,
   model de vot, Rule 30, Rule 110, Brian's Brain, automat ciclic, cristal, Sandpile,
   difuzie, incendiu, SIR): textul este completat și interpretat cu un click, apoi poate
   fi editat. Sub fiecare nume scrie rețeaua neuronală care o urmează.
2. Verifică tipurile, regulile în ordinea aplicării și inițializarea afișată.
   Rezolvă clarificările prin editarea descrierii. Rândul „Rețea neuronală” are un
   selector cu rețelele din catalog care urmează regula (prima e aleasă; celelalte apar
   dezactivate, cu motivul), iar simularea se compară apoi cu rețeaua aleasă. Dacă nu se
   potrivește niciuna, apare motivul. „Antrenează o rețea nouă” (sau „Antrenează rețeaua”,
   când nu există niciuna) învață regula din generațiile simulatorului (400 de simulări,
   apoi cel mult 40 de epoci pe procesor, apoi verificarea pe toate vecinătățile); rețeaua
   nouă e aleasă când e gata, dar poți porni simularea fără să aștepți.
3. Alege seed-ul, dimensiunile pentru o lume aleatorie și dacă păstrezi generațiile
   intermediare. O lume explicită preia dimensiunea matricei descrise. „Validează”
   verifică configurația; „Pornește” salvează generația 0.
4. „›” calculează și salvează generația următoare; „▶ Redă” parcurge generațiile
   (lent / normal / rapid) și continuă calculul când se termină istoricul. Nu există
   limită cumulativă de 1000 de generații pentru continuare. Cu istoric, până la trei
   generații se pregătesc în fundal. Numărul calculat poate depăși cadrul afișat.
5. Selectează generații salvate și inspectează celule/agenți cu un click în grilă.
   Pentru lumi de un singur rând (Rule 30) apare diagrama spațiu-timp. Pentru difuzie,
   alege `temperature` din selectorul de culoare; intensitatea folosește limitele
   declarate. „Configurația” deschide JSON-ul salvat al rulării.
6. Când o rețea din catalog se potrivește regulii, pagina simulării arată grilele
   **Simulatorul**, **Rețeaua neuronală** și **Diferențe**, iar deasupra regula așa cum
   o primește rețeaua (de exemplu `B3/S23 → 000100000 001100000`). Selectorul „Rețeaua
   neuronală” listează rețelele care se potrivesc (prima e aleasă) și, dezactivate, pe
   celelalte cu motivul. Rețeaua pornește din generația 0 și apoi folosește doar
   propriile predicții; celulele prezise greșit sunt încercuite cu roșu. „Adaugă
   generații” calculează încă N generații, iar rețeaua le preia pe măsură ce apar.
   Comparația depinde de regulă:
   - fără probabilități, **celulă cu celulă**, cu graficul celulelor ocupate și al
     celor diferite (pe un rând, și diagrama spațiu-timp a rețelei);
   - cu probabilități (incendiu, SIR), rețeaua trage la sorți cu șansele învățate, deci
     celulele diferă; se compară **proporția fiecărui tip** pe generații, în grafice
     și într-un tabel;
   - pe valori (Sandpile, difuzie), grilele sunt hărți de culoare ale proprietății, iar
     diferențele sunt celulele care se abat cu peste 0,5 boabe, respectiv 0,05.
   Când nu se potrivește nicio rețea, pagina arată o singură grilă, motivul și, dacă
   regula se poate învăța, linkul „Antrenează o rețea nouă pentru această regulă”.
7. „Întrebări” deschide un dialog cu cinci taburi: starea la generația N (cu rețeaua
   alături, dacă simularea are deja generația N), stabilizarea, apariția unei configurații desenate pe o grilă
   3 × 3, numărul de celule de un tip la generația N și ciclul. N se măsoară de la
   **starea inițială**; stabilizarea, configurația și ciclul se caută până la generația
   1000. Răspunsurile se recalculează la fiecare modificare și nu schimbă rularea.
8. „Rețele neuronale” (în meniu) este catalogul: cele 10 rețele pre-antrenate (pentru
   ce reguli, parametri, cum se compară, pe ce au fost verificate, descrierile gata care
   le folosesc) și cele „Antrenate de tine”, care se pot șterge. De aici se poate
   antrena o rețea și pentru o descriere nouă.

Fără istoric se păstrează doar starea curentă și checkpoint-ul; starea inițială
rămâne în configurație. Analiza o poate reface folosind seed-ul, chiar fără cadre
intermediare în SQLite. Ștergerea elimină simularea și cadrele ei.

## Limbajul descrierilor (Livrabilul 4)

Parserul acceptă un **limbaj natural controlat**, în română sau engleză, cu sau
fără diacritice. Separă propozițiile cu `;` sau rânduri noi. Numele de tipuri și
proprietăți au un singur cuvânt sau underscore. Textul este normalizat la litere
mici. Nu interpretează orice formulare liberă: propozițiile necunoscute cer
clarificări, fără înlocuire silențioasă cu alt automat.

Exemplu complet, cu tipuri și reguli definite de utilizator:

```text
Nume: viata;
Tipuri: gol, viu;
Vecinătate: Moore;
Margini: fixe gol;
Inițializare: gol 70%, viu 30%;
Regula: dacă este gol și are exact 3 vecini viu, devine viu;
Regula: dacă este viu și (vecini(viu) < 2 sau vecini(viu) > 3), devine gol
```

Difuzie cu proprietate continuă și inițializare explicită:

```text
Tipuri: apa;
Proprietate t pentru apa: implicit 0, minim 0, maxim 100, real;
Vecinătate: von Neumann;
Margini: circulare;
Stare inițială: apa apa apa / apa apa apa / apa apa apa;
Valoare inițială t la (1,1): 100;
Regula: dacă mereu, t = (t + suma_vecini(t)) / 5
```

Pentru inițializare aleatorie înlocuiește matricea și valoarea explicită cu
`Valori inițiale: t între 0 și 100`. Nu combina distribuții aleatorii cu matrice fixă.

Agenți cu probabilități:

```text
Tipuri: teren;
Tipuri de agenți: mers;
Agenți: mers 10 pe teren;
Regula agent: dacă este mers, se deplasează aleatoriu într-un vecin liber cu probabilitate 80%
```

Brian's Brain, trei stări:

```text
Tipuri: off, firing, dying;
Inițializare: off 80%, firing 20%;
Regula: dacă este firing, devine dying;
Regula: dacă este dying, devine off;
Regula: dacă este off și are exact 2 vecini firing, devine firing
```

Rule 30, un rând cu vecinătate stânga/dreapta:

```text
Nume: Rule 30;
Tipuri: mort, viu;
Vecinătate: (0,-1),(0,1);
Margini: fixe mort;
Stare inițială: mort mort mort viu mort mort mort;
Regula: dacă vecinul (0,-1) este viu și este mort și vecinul (0,1) este mort, devine viu;
Regula: dacă vecinul (0,-1) este mort și (este viu sau vecinul (0,1) este viu), devine viu;
Regula: dacă mereu, devine mort
```

Versiunea din „Descrieri gata de folosit” are 61 de celule, cu celula vie la mijloc.

Pentru exemplele originale sunt suficiente `Game of Life`, `Difuzie`,
`Incendiu de pădure` sau `Ecosistem cu agenți`. Pot fi urmate de parametri expliciți.
Dacă scrii reguli după numele unui exemplu, **înlocuiești toate regulile lui**.
Schimbarea definiției originale dezactivează comparația NN antrenată pentru ea.

| Element | Română | English |
| --- | --- | --- |
| Tipuri | `Tipuri: gol, viu` | `Cell types: empty, alive` |
| Agenți | `Tipuri de agenți: x; Agenți: x 3 pe gol` | `Agent types: x; Agents: x 3 on empty` |
| Proprietate | `Proprietate energie pentru x: implicit 8, minim 0, maxim 100, întreg` | `Property energy for x: default 8, min 0, max 100, integer` |
| Vecinătate | `Vecinătate: Moore`, `von Neumann` sau `(0,-1),(0,1)` | `Neighborhood: Moore` |
| Margini | `Margini: circulare` sau `fixe gol` | `Boundary: wrap` sau `fixed empty` |
| Distribuție | `Inițializare: gol 7, viu 3` | `Initialization: empty 7, alive 3` |
| Interval | `Valori inițiale: energie între 4 și 8` | `Initial values: energy between 4 and 8` |
| Matrice | `Stare inițială: gol viu / viu gol` | `Initial state: empty alive / alive empty` |
| Agent fix | `Agent inițial: x la (0,1)` | `Initial agent: x at (0,1)` |
| Valoare fixă | `Valoare inițială t la (0,1): 25` | `Initial value t at (0,1): 25` |
| Regulă | `Regula: dacă ... , ...` | `Rule: if ... then ...` |
| Regulă agent | `Regula agent: dacă ... , ...` | `Agent rule: if ... then ...` |
| Fără reguli | `Reguli: nicio schimbare` | `Rules: no changes` |

Condiții: `mereu`/`always`, `este gol`/`is empty`, `terrain is gol`,
`vecinul (0,-1) este viu`/`neighbor (0,-1) is alive`,
`are exact 2 vecini viu`/`has exactly 2 neighbors alive`. Numărarea acceptă
„cel puțin”, „cel mult”, „mai puțin de”, „mai mult de” (at least, at most,
less than, more than), inclusiv `agenti vecini`/`neighbor agents`.
Combină cu și/sau/nu (and/or/not), paranteze și comparații `= != < <= > >=`.

Expresii: numere, proprietăți declarate, `+ - * / **`, `vecini(tip)`/`neighbors(type)`,
`suma_vecini(p)`/`sum_neighbors(p)`, `agenti_vecini(tip)`/`neighbor_agents(type)`.

Acțiuni: `devine tip`/`becomes type`, `seteaza p la expresie`/`set p to expression`,
`p = expresie`, `creste p cu 1`/`increase p by 1`, `scade p cu 1`/`decrease p by 1`.
Transfer numeric: `trimite 1 grains fiecarui vecin`/`send 1 grains to each neighbor`
(după `scade grains cu 4` într-un Sandpile cu vecinătate von Neumann).
Agenții mai acceptă:

- `se deplaseaza aleatoriu intr-un vecin liber de tip teren` /
  `moves randomly to a free neighbor of type terrain`;
- `se deplaseaza spre primul vecin liber` / `moves to the first free neighbor`;
- `se deplaseaza aleatoriu intr-o celula libera` / `moves randomly to a free cell`;
- `se deplaseaza cu (0,1)` / `moves by (0,1)`;
- `terenul devine gol` / `terrain becomes empty`;
- `seteaza proprietatea celulei p la 0` / `set terrain property p to 0`;
- `consuma un vecin iepure` / `consumes a neighbor rabbit` (prima pradă disponibilă);
- `creeaza agent x la (0,1)` / `spawn agent x at (0,1)` (offset relativ);
- `dispare` / `dies` (singura acțiune în regula respectivă).

Acțiunile se combină cu și/and. La final, `cu probabilitate 20%` sau
`with probability 0.2`, inclusiv o expresie în [0,1]. Implicit probabilitatea este 1.
O regulă are cel mult o deplasare, o captură și o naștere.

Implicit pentru o definiție nouă: Moore cu 8 vecini, margini circulare,
distribuție uniformă între tipurile de celule, zero agenți, proprietăți la valoarea
implicită. Pentru proprietăți: min 0, max 100, default=min, valori reale dacă nu
scrii `întreg`. Regulile sunt obligatorii sau se cere explicit „nicio schimbare”.
Formulele care ies din limite produc o eroare cu generația afectată;
pasul invalid nu se salvează. Valorile nu sunt corectate automat.

## Întrebările despre evoluție

| Întrebare | Răspuns |
| --- | --- |
| Starea după N | Replay exact al motorului, cu lumea inițială și seed; grila poate fi afișată. |
| Numărul de celule X după N | Numără exact celulele și, separat, agenții acelui tip. |
| Apariția unei configurații | Caută un tipar de ID-uri sau o lume completă (celule, proprietăți, agenți, poziții și ID-uri), în 0…N. Prima apariție și, pentru tipare, poziția. |
| Stabilizare | Dovedită când o stare completă se repetă după un pas și evoluția este deterministă în sensul verificat de analizor. |
| Ciclu | Dovedit pentru două stări complete identice într-un model determinist; început și perioadă. |

Tiparele nu includ proprietăți/agenți și nu traversează marginea grilei. Căutarea
unei configurații complete compară exact toate datele, inclusiv ordinea agenților,
fără toleranță numerică. Interfața caută tipare;
pentru o lume completă trimite prin API `target_world` în loc de `pattern`. Absența
este dovedită pentru tot viitorul numai dacă un ciclu determinist închide evoluția
fără tipar. Altfel: „nu a fost găsit până la N”. Lipsa unei dovezi în intervalul
verificat nu înseamnă „nu există ciclu/stabilizare”.

Pentru probabilități variabile, alegeri aleatorii sau nașteri de agenți, repetarea
lumii nu dovedește viitorul: RNG-ul și contorul ID-urilor pot diferi. Analizorul
este conservator. Egalitatea lumilor include celulele, proprietățile, agenții,
pozițiile și ID-urile, cu egalitate exactă. Convergența difuziei nu implică
atingerea unei stări exact identice în N pași.

### Rețelele neuronale

Backend-ul nu citește numele automatului și nici descrierea: află regula **rulând
simulatorul** pe fiecare vecinătate (tipul celulei și al vecinilor), ceea ce dă tabelul
regulii, cu următorul tip și șansa lui. După tabel alege rețeaua:

- **Universală B/S** (2 tipuri, Moore) și **Universală elementară** (2 tipuri, vecinii din
  stânga și din dreapta) primesc grila și regula ca biți: 18 pentru naștere și
  supraviețuire cu 0–8 vecini, 8 pentru codul Wolfram. Sunt exacte pe toate cele 262.144
  de reguli B/S și pe toate cele 256 de reguli elementare (`experiments/results/universal/`).
- **Dedicatele** (Brian's Brain, automat ciclic, cristal, incendiu, SIR) au învățat câte
  o regulă; aplicația le găsește după amprenta tabelului, deci aceeași regulă scrisă cu
  alte cuvinte sau alte nume de tipuri primește aceeași rețea. Cele fără probabilități
  sunt exacte pe toate vecinătățile; cele cu probabilități dau șansele la cel mult 0,05.
- **Pe valori**: Sandpile (o proprietate întreagă, grămada de nisip) și regresia L11 a
  difuziei (o proprietate reală, media cu cei 4 vecini). Backend-ul recunoaște regula
  rulând simulatorul pe lumi aleatoare.
- **Antrenate de tine**: backend-ul generează datele cu simulatorul (400 de simulări de
  10 pași), serviciul Python antrenează rețeaua în fundal (o antrenare odată) și o
  salvează în `ai-service/trained/` (sau în `MORPHIX_TRAINED_DIR`). Se poate antrena orice
  regulă cu tabel de cel mult 300.000 de vecinătăți și 8 tipuri; agenții nu pot fi
  învățați.

Rețelele rămân o comparație, fără rol în dovezile de stabilizare sau cicluri, și urmează
cel mult 1000 de generații (mai puține pentru grile peste 1000 de celule: celule ×
generații ≤ 1.000.000). Prin API, `compare_prediction` compară și regresia difuziei
(eroare medie absolută a temperaturii).

## Structură și verificare

| Director/fișier | Rol |
| --- | --- |
| backend/src/models | Lumea, definiția, condițiile, expresiile, acțiunile, contractele JSON. |
| backend/src/simulator.rs | Evoluție sincronă; prima regulă potrivită se aplică. Conflictele agenților se rezolvă în ordinea lor. |
| backend/src/world_initializer.rs | Generare cu seed și ponderi/intervale; clonează lumile fixe. |
| backend/src/simulation_store.rs | SQLite, cadre salvate, checkpoint de continuare. |
| backend/src/analysis.rs | Replay și răspunsuri exacte, fără modificarea DB. |
| backend/src/api.rs | Validarea cererilor și endpoint-uri HTTP. |
| ai-service | Parser controlat, inferență NN locală opțională. |
| frontend/src/app/simulations | Lista, crearea, vizualizarea, redarea, comparația cu rețeaua și întrebările. |
| frontend/src/app/networks | Catalogul rețelelor și antrenarea uneia noi. |
| experiments | Dataseturi din motor, antrenare, evaluare, rezultate, conversații. |
| scripts/package_final.py | Împachetarea proiectului și verificarea manifestului SHA-256. |

API nou: `POST /simulations/{id}/analyze` primește
`{"generation":50,"type_id":1,"pattern":[[0,1]],"compare_prediction":false}`.
`GET /simulations/{id}/network?from=K&model=ID` întoarce, pentru generațiile K…ultima
calculată (K implicit 0), grila simulatorului, grila rețelei și numărul de celule
diferite (la rețelele pe valori, și valorile cu eroarea medie și maximă), plus rețeaua
aleasă (`model` sau prima care se potrivește), `comparison` (`cells`, `proportions`,
`values`), `rule`, `rule_bits`, lista `networks` cu motivele și `max_generation`.
Dacă nu se potrivește nicio rețea, răspunsul are `available: false` și motivul; 422 dacă
`model` nu se potrivește, 503 dacă serviciul Python nu răspunde.
Catalogul: `GET /networks`, `POST /networks/match` (`{"automaton": …}`: ce rețea primește
o regulă), `POST /networks/train` (și pentru o regulă care are deja rețele),
`GET`/`DELETE /networks/jobs/{id}` (progresul, anularea), `DELETE /networks/{id}` (doar
rețelele antrenate în aplicație).
Contractele simulatorului sunt în `backend/README.md`.

Limite: JSON 256 KiB, 64 reguli, 32 offseturi, 512 noduri, adâncime 16;
100000 unități de stare/proprietăți pentru o lume și pentru un lot `/run` cu
istoric. `/step` poate continua fără limită cumulativă de generații.
Analiza verifică maximum 1000 pași și 2000000 unități cumulate; căutarea tiparelor
are buget estimat 20000000 comparații. Memoria pentru repetiții este 8 MiB;
atingerea limitei este anunțată și nu invalidează starea/numărătoarea la N.
Frontendul acceptă seed-uri/ID-uri exacte în JavaScript (≤2^53−1).

```powershell
cargo test --locked --manifest-path backend/Cargo.toml
cd frontend
npm test -- --watch=false
npm run build
cd ../ai-service
../experiments/.venv/Scripts/python.exe -m unittest -v
cd ..
./experiments/.venv/Scripts/python.exe -m unittest discover -s experiments -v
```

Scenariu de prezentare: GoL → interpretează → seed aleatoriu → pornește → „▶ Redă” →
„Întrebări”: starea la N=20, stabilizarea, configurația (glider-ul implicit),
celulele `alive` la N=20 și ciclul → redeschide din listă.
Repetă cu difuzie (culoare după temperatură), agenți mobili și Brian's Brain.
Rule 30: „Descrieri gata de folosit” → Rule 30 → pornește → „▶ Redă”; diagrama
spațiu-timp desenează triunghiul. Pentru NN, vezi „Demonstrația livrabilului 3”.
Pentru un ciclu evident: GoL cu matrice `gol gol gol gol gol / gol gol gol gol gol /
gol viu viu viu gol / gol gol gol gol gol / gol gol gol gol gol`, N=8: perioadă 2.

## Demonstrația livrabilului 3

Livrabilul 3 cere un dataset de generații și un experiment NN pe el.

1. **Datasetul**: `backend/src/bin/export_dataset.rs` rulează simulatorul Rust și scrie
   perechile (generația t, generația t+1); `experiments/README.md` descrie fișierele.
2. **Experimentul**: `experiments/train.py` antrenează CNN-ul de 1.409 parametri pentru
   Game of Life; rezultatele (100% pe test, 0 celule greșite în 50 de pași autonomi)
   sunt în `experiments/results/game-of-life/`.
3. **Rețeaua universală**: `export_dataset --automaton life-like` dă fiecărei simulări
   altă regulă (10.000 de reguli), iar `experiments/universal.py` antrenează o rețea
   care primește regula ca intrare. Game of Life, HighLife, Rule 30, Rule 110 și
   celelalte reguli cunoscute apar doar în test. Rețeaua e exactă pe toate cele 262.144
   de reguli B/S și pe toate cele 256 de reguli elementare
   (`experiments/results/universal/report.md`).
4. **Rețelele dedicate**: `experiments/dedicated.py` exportă cu
   `export_dataset --definition` generațiile fiecărei reguli din descrierile gata
   (Brian's Brain, automat ciclic, cristal, Sandpile, incendiu, SIR) și antrenează câte o
   rețea numai pe ele (`experiments/results/networks/*/report.md`).
5. **În aplicație**: pornește serviciul Python cu PyTorch, creează o simulare din
   descrierile gata și apasă „Redă” sau „Adaugă generații”. Rețeaua și simulatorul
   pornesc din aceeași lume inițială, iar graficul arată pe fiecare generație câte celule
   diferă (0 pe simulările încercate fără probabilități). Pentru o regulă nouă, „Simulare
   nouă” oferă „Antrenează rețeaua”; catalogul complet e în „Rețele neuronale”.
   La „Întrebări”, tabul „Starea” compară cele două la orice generație calculată.

Limbajul descrierilor din „Simulare nouă” este începutul livrabilului 4.

## Livrabile și predare

`livrabil-3` păstrează L11; `livrabil-final` conține aplicația finală.
`main` și backup-ul simulatorului nu sunt rescrise. L11 include patru dataseturi
(40000 tranziții), experimentele NN GoL pe trei dimensiuni/trei seed-uri și regresia
difuziei, cu baseline-uri și evaluări autonome. Pe branch-ul final se adaugă trei
dataseturi: 12000 lumi GoL cu răspunsurile exacte la cele 5 întrebări (N = 100),
2000 simulări Rule 30 și coloana centrală Rule 30 (10001 biți), cu experimentele
„întrebări din starea inițială” și „salt peste k pași”, plus două dataseturi cu câte
o regulă pe simulare (10.000 de reguli B/S și cele 256 de reguli elementare) pentru
rețeaua universală. Vezi `experiments/README.md`
și rapoartele din `experiments/results/`. Rezultatele descriu datele evaluate și
nu garantează precizia pe orice lume nouă.

Arhiva cu surse, date, modele și exportul public al conversației:

```powershell
python scripts/package_final.py --output experiments/deliverables/morphix-final.zip
```

Scriptul refuză suprascrierea unei arhive și verifică fiecare fișier după creare.
Nu include dependențe instalate, baze reale, `.env`, `.git` sau logurile interne
ale asistentului. Exporturile JSON/HTML din `experiments/interactions` includ
mesajele publice și imaginile disponibile până la momentul exportului.
Conversațiile ulterioare necesită actualizarea exportului înainte de predare.
