import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { AnalysisResponse, NetworkRollout, StoredSimulation } from '../simulation.models';
import { SimulationQuestions } from './simulation-questions';

const cell = (type_id: number) => ({ type_id, properties: {} });
const world = (ids: number[][]) => ({ cells: ids.map((row) => row.map(cell)), agents: [] });
const GLIDER = [
  [0, 1, 0],
  [0, 0, 1],
  [1, 1, 1],
];

function simulation(): StoredSimulation {
  return {
    id: 7,
    created_at: '2026-12-10T00:00:00Z',
    history: [],
    request: {
      automaton: {
        name: 'Life',
        object_types: [
          { id: 0, name: 'dead', properties: {} },
          { id: 1, name: 'alive', properties: {} },
        ],
        neighborhood: { offsets: [[0, 1]] },
        boundary: { kind: 'wrap' },
        rules: [],
      },
      initial_world: world(GLIDER),
      generations: 0,
      seed: 1,
      save_history: true,
    },
  };
}

function result(overrides: Partial<AnalysisResponse>): AnalysisResponse {
  return {
    generation: 0,
    world: world(GLIDER),
    type_id: 0,
    cell_count: 0,
    agent_count: 0,
    deterministic: true,
    stable_from: null,
    repetition: null,
    repetition_search_complete: true,
    pattern: null,
    prediction: null,
    prediction_error: null,
    ...overrides,
  };
}

const FITS = {
  available: true,
  reason: null,
  trainable: false,
  network: 'life-like',
  kind: 'life-like',
  comparison: 'cells' as const,
  networks: [],
};

describe('SimulationQuestions', () => {
  let fixture: ComponentFixture<SimulationQuestions>;
  let component: SimulationQuestions;
  let http: HttpTestingController;
  const text = () => fixture.nativeElement.textContent as string;
  const show = (tab: number) => {
    component.tab.set(tab);
    fixture.detectChanges();
  };

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [SimulationQuestions],
      providers: [provideHttpClient(), provideHttpClientTesting()],
    }).compileComponents();
    fixture = TestBed.createComponent(SimulationQuestions);
    component = fixture.componentInstance;
    http = TestBed.inject(HttpTestingController);
    fixture.componentRef.setInput('simulation', simulation());
  });

  afterEach(() => {
    fixture.destroy();
    http.verify({ ignoreCancelled: true });
  });

  it('answers all five questions and compares the state with the network', () => {
    const network: NetworkRollout = {
      ...FITS,
      model: 'Universală B/S',
      rule: 'B3/S23',
      rule_bits: '000100000 001100000',
      max_generation: 1000,
      generations: [
        GLIDER,
        [
          [0, 0, 0],
          [1, 0, 0],
          [0, 1, 1],
        ],
      ].map((grid, generation) => ({
        generation,
        simulator: grid,
        network: grid,
        mismatched_cells: 0,
      })),
    };
    fixture.componentRef.setInput('network', network);
    component.generationText.set('1');
    fixture.detectChanges();

    const [atOne, longRun] = http.match('/api/simulations/7/analyze');
    expect(atOne.request.body).toEqual({ generation: 1, type_id: 1, compare_prediction: false });
    expect(longRun.request.body).toEqual({
      generation: 1000,
      type_id: 0,
      pattern: GLIDER,
      compare_prediction: false,
    });
    atOne.flush(
      result({
        generation: 1,
        world: world([
          [0, 0, 0],
          [1, 0, 1],
          [0, 1, 1],
        ]),
        cell_count: 4,
      }),
    );
    longRun.flush(
      result({
        generation: 1000,
        repetition: { first_generation: 4, repeated_generation: 6, period: 2, proven_cycle: true },
        pattern: { found_at: 0, position: { row: 0, col: 0 }, absence_proven: false },
      }),
    );
    const worlds = http.match('/api/simulations/7/analyze');
    expect(worlds.map((request) => request.request.body.generation)).toEqual([0, 4, 6]);
    for (const request of worlds) {
      request.flush(result({ generation: request.request.body.generation }));
    }
    fixture.detectChanges();

    expect(text()).toContain('Rețeaua, din generația 0');
    expect(text()).toContain('Diferențe: 1 celulă diferită');
    show(1);
    expect(text()).toContain('Niciodată.');
    expect(text()).toContain('Oscilează cu perioada 2 de la generația 4.');
    show(2);
    expect(text()).toContain('Da, la generația 0.');
    expect(text()).toContain('Rândul 0, coloana 0.');
    expect(component.match()).not.toBeNull();
    show(3);
    expect(fixture.nativeElement.querySelector('strong').textContent.trim()).toBe('4');
    expect(text()).toContain('din 9');
    show(4);
    expect(text()).toContain('Da, perioada 2.');
    expect(text()).toContain('Generația 4');
    expect(text()).toContain('Generația 6');
    http.expectNone('/api/simulations/7/analyze');
  });

  it('shows past the network only the simulator, and validates the generation', () => {
    const network: NetworkRollout = {
      ...FITS,
      model: 'Universală B/S',
      rule: 'B3/S23',
      rule_bits: '000100000 001100000',
      max_generation: 1000,
      generations: [{ generation: 0, simulator: GLIDER, network: GLIDER, mismatched_cells: 0 }],
    };
    fixture.componentRef.setInput('network', network);
    fixture.detectChanges();
    const [atFifty, longRun] = http.match('/api/simulations/7/analyze');
    atFifty.flush(result({ generation: 50 }));
    longRun.flush(result({ generation: 1000 }));
    fixture.detectChanges();
    expect(text()).toContain('Rețeaua are generațiile 0–0. Pentru mai multe');
    expect(text()).toContain('Diferențe: —');
    fixture.componentRef.setInput('network', { ...network, max_generation: 40 });
    fixture.detectChanges();
    expect(text()).toContain('Pe grila asta, rețeaua merge până la generația 40.');

    component.generationText.set('1001');
    fixture.detectChanges();
    http.expectNone('/api/simulations/7/analyze');
    expect(text()).toContain('Alege o generație între 0 și 1000.');
  });

  it('searches again when the configuration changes and reports errors', () => {
    fixture.detectChanges();
    const [atFifty, longRun] = http.match('/api/simulations/7/analyze');
    atFifty.flush(result({ generation: 50 }));
    longRun.flush(
      result({
        generation: 1000,
        pattern: { found_at: null, position: null, absence_proven: false },
      }),
    );
    show(2);
    expect(text()).toContain('Nu până la generația 1000.');

    component.cycleCell(0, 0);
    fixture.detectChanges();
    const search = http.expectOne('/api/simulations/7/analyze');
    expect(search.request.body.pattern[0]).toEqual([1, 1, 0]);
    search.flush({ error: 'Prea mult' }, { status: 422, statusText: 'Unprocessable Entity' });
    fixture.detectChanges();
    expect(text()).toContain('Prea mult');
  });
});
