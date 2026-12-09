/** Ready-made natural-language descriptions, accepted by the local parser as written. */
export interface DescriptionExample {
  id: string;
  name: string;
  text: string;
}

const rule30Row = [...Array(61)].map((_, index) => (index === 30 ? 'viu' : 'gol')).join(' ');

export const DESCRIPTION_EXAMPLES: DescriptionExample[] = [
  {
    id: 'game-of-life',
    name: 'Game of Life',
    text: `Nume: Game of Life;
Tipuri: mort, viu;
Vecinătate: Moore;
Margini: fixe mort;
Inițializare: mort 70%, viu 30%;
Regula: dacă este mort și are exact 3 vecini viu, devine viu;
Regula: dacă este viu și (vecini(viu) < 2 sau vecini(viu) > 3), devine mort`,
  },
  {
    id: 'brians-brain',
    name: "Brian's Brain",
    text: `Nume: Brian's Brain;
Tipuri: off, firing, dying;
Vecinătate: Moore;
Margini: circulare;
Inițializare: off 80%, firing 20%;
Regula: dacă este firing, devine dying;
Regula: dacă este dying, devine off;
Regula: dacă este off și are exact 2 vecini firing, devine firing`,
  },
  {
    id: 'rule-30',
    name: 'Rule 30',
    text: `Nume: Rule 30;
Tipuri: gol, viu;
Vecinătate: (0,-1),(0,1);
Margini: fixe gol;
Stare inițială: ${rule30Row};
Regula: dacă vecinul (0,-1) este viu și este gol și vecinul (0,1) este gol, devine viu;
Regula: dacă vecinul (0,-1) este gol și (este viu sau vecinul (0,1) este viu), devine viu;
Regula: dacă mereu, devine gol`,
  },
  {
    id: 'cyclic',
    name: 'Automat ciclic',
    text: `Nume: Automat ciclic;
Tipuri: s0, s1, s2, s3;
Vecinătate: Moore;
Margini: circulare;
Inițializare: s0 25%, s1 25%, s2 25%, s3 25%;
Regula: dacă este s0 și are cel puțin 2 vecini s1, devine s1;
Regula: dacă este s1 și are cel puțin 2 vecini s2, devine s2;
Regula: dacă este s2 și are cel puțin 2 vecini s3, devine s3;
Regula: dacă este s3 și are cel puțin 2 vecini s0, devine s0`,
  },
  {
    id: 'forest-fire',
    name: 'Incendiu de pădure',
    text: `Nume: Incendiu de pădure;
Tipuri: gol, copac, foc;
Vecinătate: von Neumann;
Margini: fixe gol;
Inițializare: gol 20%, copac 78%, foc 2%;
Regula: dacă este foc, devine gol;
Regula: dacă este copac și are cel puțin 1 vecini foc, devine foc;
Regula: dacă este gol, devine copac cu probabilitate 1%`,
  },
  {
    id: 'epidemic',
    name: 'Epidemie SIR',
    text: `Nume: Epidemie SIR;
Tipuri: s, i, r;
Vecinătate: Moore;
Margini: circulare;
Inițializare: s 95%, i 5%;
Regula: dacă este s și are cel puțin 2 vecini i, devine i;
Regula: dacă este i, devine r cu probabilitate 30%`,
  },
  {
    id: 'voter',
    name: 'Model de vot',
    text: `Nume: Model de vot;
Tipuri: a, b;
Vecinătate: Moore;
Margini: circulare;
Inițializare: a 50%, b 50%;
Regula: dacă este a și vecini(b) > vecini(a), devine b;
Regula: dacă este b și vecini(a) > vecini(b), devine a`,
  },
  {
    id: 'crystal',
    name: 'Creștere de cristal',
    text: `Nume: Creștere de cristal;
Tipuri: gol, cristal;
Vecinătate: von Neumann;
Margini: fixe gol;
Stare inițială: ${[...Array(21)]
      .map((_, row) =>
        [...Array(21)].map((_, col) => (row === 10 && col === 10 ? 'cristal' : 'gol')).join(' '),
      )
      .join(' / ')};
Regula: dacă este gol și are exact 1 vecini cristal, devine cristal`,
  },
  {
    id: 'sandpile',
    name: 'Sandpile',
    text: `Nume: Sandpile;
Tipuri: gramada;
Proprietate grains pentru gramada: implicit 0, minim 0, maxim 1000, întreg;
Vecinătate: von Neumann;
Margini: fixe gramada;
Valori inițiale: grains între 0 și 7;
Regula: dacă grains >= 4, scade grains cu 4 și trimite 1 grains fiecarui vecin`,
  },
  {
    id: 'diffusion',
    name: 'Difuzie',
    text: `Nume: Difuzie;
Tipuri: apa;
Proprietate t pentru apa: implicit 0, minim 0, maxim 100, real;
Vecinătate: von Neumann;
Margini: circulare;
Valori inițiale: t între 0 și 100;
Regula: dacă mereu, t = (t + suma_vecini(t)) / 5`,
  },
];
