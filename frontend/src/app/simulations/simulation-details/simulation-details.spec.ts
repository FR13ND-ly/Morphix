import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ActivatedRoute, convertToParamMap, provideRouter, Router } from '@angular/router';
import { BehaviorSubject } from 'rxjs';
import { vi } from 'vitest';
import { NetworkRollout, StoredSimulation } from '../simulation.models';
import { SimulationDetails } from './simulation-details';

const FITS = {
  available: true,
  reason: null,
  trainable: false,
  network: 'life-like',
  kind: 'life-like',
  comparison: 'cells' as const,
  networks: [
    { id: 'life-like', name: 'Universală B/S', fits: true, reason: null },
    { id: 'game-of-life', name: 'Doar Game of Life', fits: true, reason: null },
    { id: 'elementary', name: 'Universală elementară', fits: false, reason: 'altă vecinătate' },
  ],
};

describe('SimulationDetails', () => {
  let component: SimulationDetails;
  let fixture: ComponentFixture<SimulationDetails>;
  let http: HttpTestingController;
  let params: BehaviorSubject<ReturnType<typeof convertToParamMap>>;
  let saved: StoredSimulation;

  beforeEach(async () => {
    params = new BehaviorSubject(convertToParamMap({ id: '7' }));
    saved = {
      id: 7,
      created_at: '2026-11-04T00:00:00Z',
      request: {
        automaton: {
          name: 'Test',
          object_types: [{ id: 0, name: 'Gol', properties: {} }],
          neighborhood: { offsets: [[0, 1]] },
          boundary: { kind: 'wrap' },
          rules: [],
        },
        initial_world: { cells: [[{ type_id: 0, properties: {} }]], agents: [] },
        generations: 1,
        seed: 42,
        save_history: true,
      },
      history: [0, 1].map((generation) => ({
        generation,
        world: { cells: [[{ type_id: 0, properties: {} }]], agents: [] },
      })),
    };
    await TestBed.configureTestingModule({
      imports: [SimulationDetails],
      providers: [provideHttpClient(), provideHttpClientTesting(), provideRouter([])],
    }).compileComponents();

    vi.spyOn(TestBed.inject(ActivatedRoute), 'paramMap', 'get').mockReturnValue(
      params.asObservable(),
    );
    fixture = TestBed.createComponent(SimulationDetails);
    component = fixture.componentInstance;
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => {
    fixture.destroy();
    http.match((request) => request.url.endsWith('/network'));
    http.verify({ ignoreCancelled: true });
    vi.restoreAllMocks();
  });

  it('shows the saved generation number when only the final frame is retained', () => {
    saved.request.generations = 12;
    saved.request.save_history = false;
    saved.history = [{ generation: 12, world: saved.request.initial_world }];
    http.expectOne('/api/simulations/7').flush(saved);
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('h2').textContent).toBe('Generația 12');
    const controls: NodeListOf<HTMLButtonElement> =
      fixture.nativeElement.querySelectorAll('nav button');
    expect(controls[0].disabled).toBe(true);
    expect(controls[1].disabled).toBe(false);
    expect(fixture.nativeElement.textContent).toContain(
      'Generațiile intermediare nu au fost păstrate',
    );
  });

  it('navigates the retained history without changing stored worlds', () => {
    http.expectOne('/api/simulations/7').flush(saved);
    component.selectFrame(1);
    expect(component.generation()?.generation).toBe(1);
    component.selectFrame(20);
    expect(component.generation()?.generation).toBe(1);
    component.selectFrame(0);
    expect(component.generation()?.generation).toBe(0);
    expect(component.simulation()?.history).toEqual(saved.history);
  });

  it('inspects selected cells and displays agent properties', () => {
    saved.history[0].world.agents = [
      {
        id: 2,
        position: { row: 0, col: 0 },
        state: { type_id: 0, properties: {} },
      },
    ];
    http.expectOne('/api/simulations/7').flush(saved);
    fixture.detectChanges();
    fixture.nativeElement.querySelector('button[aria-label="Celula 0, 0: Gol"]').click();
    fixture.detectChanges();
    expect(component.inspectedState()?.type_id).toBe(0);
    expect(fixture.nativeElement.textContent).toContain('Celula (0, 0)');
    expect(fixture.nativeElement.textContent).toContain('Agenți: 1');
    expect(fixture.nativeElement.querySelector('a[href="/simulations/new?copyFrom=7"]')).toBeNull();
  });

  it('shows missing simulations and can load another ID on the same page', () => {
    http
      .expectOne('/api/simulations/7')
      .flush({ error: 'Simulation not found' }, { status: 404, statusText: 'Not Found' });
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('[role="alert"]').textContent).toContain(
      'Simulation not found',
    );
    params.next(convertToParamMap({ id: '8' }));
    http.expectOne('/api/simulations/8').flush({ ...saved, id: 8 });
    expect(component.simulation()?.id).toBe(8);
    expect(component.error()).toBe('');
  });

  it('moves agent markers and updates the selected cell when changing generations', () => {
    saved.request.initial_world.cells = [
      [
        { type_id: 0, properties: {} },
        { type_id: 0, properties: {} },
      ],
    ];
    saved.history = [0, 1].map((generation) => ({
      generation,
      world: {
        cells: [
          [
            { type_id: 0, properties: {} },
            { type_id: 0, properties: {} },
          ],
        ],
        agents: [
          { id: 5, position: { row: 0, col: generation }, state: { type_id: 0, properties: {} } },
        ],
      },
    }));
    http.expectOne('/api/simulations/7').flush(saved);
    fixture.detectChanges();
    const first = fixture.nativeElement.querySelector(
      'button[aria-label="Celula 0, 0: Gol"]',
    ) as HTMLButtonElement;
    expect(first.querySelector('span')).toBeTruthy();
    first.click();
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('aside').textContent).toContain('Agent #5');
    component.selectFrame(1);
    fixture.detectChanges();
    expect(first.querySelector('span')).toBeNull();
    expect(component.inspectedAgents()).toEqual([]);
    const second = fixture.nativeElement.querySelector(
      'button[aria-label="Celula 0, 1: Gol"]',
    ) as HTMLButtonElement;
    expect(second.querySelector('span')).toBeTruthy();
    second.click();
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('aside').textContent).toContain('Agent #5');
    expect(saved.history[0].world.agents[0].position.col).toBe(0);
  });

  it('reuses the in-flight preparation when the user reaches the end and keeps cached navigation immediate', () => {
    http.expectOne('/api/simulations/7').flush(saved);
    const step = http.expectOne('/api/simulations/7/step');
    component.next();
    expect(component.generation()?.generation).toBe(1);
    http.expectNone('/api/simulations/7/step');
    component.next();
    component.next();
    http.expectNone('/api/simulations/7/step');
    expect(step.request.method).toBe('POST');
    expect(step.request.body).toEqual({ generation: 1 });
    step.flush({ generation: 2, world: saved.request.initial_world });
    const refill = http.expectOne('/api/simulations/7/step');
    expect(refill.request.body).toEqual({ generation: 2 });
    expect(component.generation()?.generation).toBe(2);
    expect(component.simulation()?.request.generations).toBe(2);
    expect(component.simulation()?.history.map((frame) => frame.generation)).toEqual([0, 1, 2]);
    fixture.detectChanges();
    const selector: HTMLSelectElement = fixture.nativeElement.querySelector(
      '[aria-label="Generația afișată"]',
    );
    expect(selector.value).toBe('2');
    component.selectFrame(1);
    fixture.detectChanges();
    expect(selector.value).toBe('1');
    component.next();
    http.expectNone('/api/simulations/7/step');
    expect(component.generation()?.generation).toBe(2);
  });

  it('keeps the displayed world after a failed step and permits a retry', () => {
    http.expectOne('/api/simulations/7').flush(saved);
    component.selectFrame(1);
    component.next();
    http
      .expectOne('/api/simulations/7/step')
      .flush({ error: 'Invalid generated value' }, { status: 422, statusText: 'Invalid' });
    fixture.detectChanges();
    expect(component.generation()?.generation).toBe(1);
    expect(component.simulation()?.history).toEqual(saved.history);
    expect(fixture.nativeElement.querySelector('h1').textContent).toBe('Test');
    expect(fixture.nativeElement.querySelector('[role="alert"]').textContent).toContain(
      'Invalid generated value',
    );
    expect(component.advancing()).toBe(false);
    component.next();
    http
      .expectOne('/api/simulations/7/step')
      .flush({ generation: 2, world: saved.request.initial_world });
    expect(component.stepError()).toBe('');
  });

  it('cancels an in-flight step on navigation without replacing the new simulation', () => {
    http.expectOne('/api/simulations/7').flush(saved);
    component.selectFrame(1);
    component.next();
    const obsolete = http.expectOne('/api/simulations/7/step');
    params.next(convertToParamMap({ id: '8' }));
    expect(obsolete.cancelled).toBe(true);
    http.expectOne('/api/simulations/8').flush({ ...saved, id: 8 });
    expect(component.simulation()?.id).toBe(8);
    expect(component.advancing()).toBe(false);
  });

  it('continues beyond generation 1000 and respects older final-only simulations', () => {
    saved.request.save_history = false;
    saved.request.generations = 1000;
    saved.history = [{ generation: 1000, world: saved.request.initial_world }];
    http.expectOne('/api/simulations/7').flush(saved);
    component.next();
    http
      .expectOne('/api/simulations/7/step')
      .flush({ generation: 1001, world: saved.request.initial_world });
    expect(component.generation()?.generation).toBe(1001);
    expect(component.simulation()?.history.length).toBe(1);
    fixture.detectChanges();
    const next: HTMLButtonElement = fixture.nativeElement.querySelector(
      '[aria-label="Generația următoare"]',
    );
    expect(next.disabled).toBe(false);
  });

  it('prepares only three generations ahead without advancing the visible world', () => {
    saved.history = [saved.history[0]];
    saved.request.generations = 0;
    http.expectOne('/api/simulations/7').flush(saved);
    for (let generation = 0; generation < 3; generation++) {
      const preparation = http.expectOne('/api/simulations/7/step');
      expect(preparation.request.body).toEqual({ generation });
      expect(component.prefetching()).toBe(true);
      preparation.flush({ generation: generation + 1, world: saved.request.initial_world });
      expect(component.generation()?.generation).toBe(0);
    }
    http.expectNone('/api/simulations/7/step');
    expect(component.prefetching()).toBe(false);
    expect(component.simulation()?.history.map((frame) => frame.generation)).toEqual([0, 1, 2, 3]);
    component.next();
    expect(component.generation()?.generation).toBe(1);
    expect(component.advancing()).toBe(false);
    const refill = http.expectOne('/api/simulations/7/step');
    expect(refill.request.body).toEqual({ generation: 3 });
    component.selectFrame(0);
    refill.flush({ generation: 4, world: saved.request.initial_world });
    expect(component.generation()?.generation).toBe(0);
    http.expectNone('/api/simulations/7/step');
  });

  it('pauses failed preparation without disturbing the world and retries only on an explicit step', () => {
    http.expectOne('/api/simulations/7').flush(saved);
    http
      .expectOne('/api/simulations/7/step')
      .flush({ error: 'Temporary error' }, { status: 500, statusText: 'Error' });
    expect(component.generation()?.generation).toBe(0);
    expect(component.stepError()).toBe('');
    component.next();
    expect(component.generation()?.generation).toBe(1);
    http.expectNone('/api/simulations/7/step');
    component.next();
    expect(component.advancing()).toBe(true);
    http
      .expectOne('/api/simulations/7/step')
      .flush({ generation: 2, world: saved.request.initial_world });
    expect(component.generation()?.generation).toBe(2);
  });

  it('keeps the same navigation status element while calculation starts and stops', () => {
    saved.history = [saved.history[0]];
    http.expectOne('/api/simulations/7').flush(saved);
    fixture.detectChanges();
    const status: HTMLElement = fixture.nativeElement.querySelector('nav [role="status"]');
    const world: HTMLElement = fixture.nativeElement.querySelector(
      '[aria-label="Grila simulării"]',
    );
    expect(status.getAttribute('aria-busy')).toBe('true');
    http
      .expectOne('/api/simulations/7/step')
      .flush({ error: 'Temporary error' }, { status: 500, statusText: 'Error' });
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('nav [role="status"]')).toBe(status);
    expect(status.getAttribute('aria-busy')).toBe('false');
    expect(fixture.nativeElement.querySelector('[aria-label="Grila simulării"]')).toBe(world);
    expect(
      fixture.nativeElement.querySelector('nav').parentElement.nextElementSibling.textContent,
    ).not.toContain('Se calculează');
  });

  it('pauses preparation during confirmation and resumes after cancellation', () => {
    http.expectOne('/api/simulations/7').flush(saved);
    const preparation = http.expectOne('/api/simulations/7/step');
    component.askDelete();
    component.next();
    preparation.flush({ generation: 2, world: saved.request.initial_world });
    expect(component.generation()?.generation).toBe(0);
    http.expectNone('/api/simulations/7/step');
    http.expectNone((request) => request.method === 'DELETE');
    component.cancelDelete();
    expect(component.confirmingDelete()).toBe(false);
    http.expectOne('/api/simulations/7/step');
  });

  it('deletes only after confirmation, prevents duplicate requests and opens the list', () => {
    http.expectOne('/api/simulations/7').flush(saved);
    const preparation = http.expectOne('/api/simulations/7/step');
    const navigate = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
    component.confirmDelete();
    http.expectNone((request) => request.method === 'DELETE');
    component.askDelete();
    component.confirmDelete();
    component.confirmDelete();
    const deletion = http.expectOne((request) => request.method === 'DELETE');
    expect(deletion.request.url).toBe('/api/simulations/7');
    deletion.flush(null, { status: 204, statusText: 'No Content' });
    expect(navigate).toHaveBeenCalledWith(['/simulations']);
    expect(preparation.cancelled).toBe(true);
  });

  it('keeps the simulation and confirmation after a deletion error and permits retry', () => {
    vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
    http.expectOne('/api/simulations/7').flush(saved);
    component.askDelete();
    component.confirmDelete();
    http
      .expectOne((request) => request.method === 'DELETE')
      .flush({ error: 'Storage unavailable' }, { status: 500, statusText: 'Error' });
    fixture.detectChanges();
    expect(component.simulation()?.id).toBe(7);
    expect(component.confirmingDelete()).toBe(true);
    expect(component.deleting()).toBe(false);
    expect(fixture.nativeElement.querySelector('[role="alert"]').textContent).toContain(
      'Storage unavailable',
    );
    component.confirmDelete();
    http
      .expectOne((request) => request.method === 'DELETE')
      .flush(null, { status: 204, statusText: 'No Content' });
  });

  function lifeLike(): NetworkRollout {
    const cell = (type_id: number) => ({ type_id, properties: {} });
    saved.request.automaton.object_types = [
      { id: 0, name: 'dead', properties: {} },
      { id: 1, name: 'alive', properties: {} },
    ];
    saved.request.automaton.neighborhood.offsets = [
      [-1, -1],
      [-1, 0],
      [-1, 1],
      [0, -1],
      [0, 1],
      [1, -1],
      [1, 0],
      [1, 1],
    ];
    const world = { cells: [[cell(0), cell(1)]], agents: [] };
    saved.request.initial_world = world;
    saved.request.generations = 2;
    saved.history = [0, 1, 2].map((generation) => ({ generation, world }));
    return {
      ...FITS,
      model: 'Universală B/S',
      rule: 'B3/S23',
      rule_bits: '000100000 001100000',
      max_generation: 1000,
      generations: [0, 1, 2].map((generation) => networkFrame(generation)),
    };
  }

  function networkFrame(generation: number) {
    return {
      generation,
      simulator: [[0, 1]],
      network: generation === 1 ? [[1, 1]] : [[0, 1]],
      mismatched_cells: generation === 1 ? 1 : 0,
    };
  }

  it('shows the simulator, the network and their differences side by side', () => {
    const rollout = lifeLike();
    const world = saved.request.initial_world;
    http.expectOne('/api/simulations/7').flush(saved);
    http.expectOne('/api/simulations/7/network?from=0').flush(rollout);
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('Generația 0 e intrarea rețelei');
    expect(fixture.nativeElement.textContent).not.toContain('regula ca biți');
    expect(fixture.nativeElement.textContent).toContain('0 celule diferite');
    expect(fixture.nativeElement.querySelector('app-network-chart')).not.toBeNull();
    expect(fixture.nativeElement.textContent).toContain('1 celulă diferită în cele 2 generații');

    component.selectFrame(1);
    fixture.detectChanges();
    expect(component.wrongCells()).toEqual([[true, false]]);
    expect(fixture.nativeElement.textContent).toContain('Pornește din generația 0, fără simulator');

    http.expectOne('/api/simulations/7/step').flush({ generation: 3, world });
    http
      .expectOne('/api/simulations/7/network?from=3&model=life-like')
      .flush({ ...rollout, generations: [networkFrame(3)] });
    http.expectOne('/api/simulations/7/step').flush({ generation: 4, world });
    http.expectNone('/api/simulations/7/step');
    component.selectFrame(4);
    fixture.detectChanges();
    expect(component.wrongCells()).toBeNull();
    expect(fixture.nativeElement.textContent).toContain('Se calculează');
    http
      .expectOne('/api/simulations/7/network?from=4&model=life-like')
      .flush({ ...rollout, generations: [networkFrame(4)] });
    fixture.detectChanges();
    expect(component.wrongCells()).toEqual([[false, false]]);

    component.network.update(
      (known) =>
        known && { ...known, max_generation: 3, generations: known.generations.slice(0, 4) },
    );
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain(
      'Pe grila asta, rețeaua merge până la generația 3',
    );
  });

  it('adds the chosen number of generations and the network follows them', () => {
    const rollout = lifeLike();
    const world = saved.request.initial_world;
    saved.history.push({ generation: 3, world });
    saved.request.generations = 3;
    http.expectOne('/api/simulations/7').flush(saved);
    http
      .expectOne('/api/simulations/7/network?from=0')
      .flush({ ...rollout, generations: [0, 1, 2, 3].map(networkFrame) });
    http.expectNone('/api/simulations/7/step');

    component.addCount.setValue(0);
    component.toggleAdding();
    expect(component.stepError()).toBe('Alege între 1 și 1000 de generații noi.');

    component.addCount.setValue(2);
    component.toggleAdding();
    fixture.detectChanges();
    expect(component.adding()).toBe(true);
    expect(fixture.nativeElement.textContent).toContain('Oprește');
    http.expectOne('/api/simulations/7/step').flush({ generation: 4, world });
    http
      .expectOne('/api/simulations/7/network?from=4&model=life-like')
      .flush({ ...rollout, generations: [networkFrame(4)] });
    http.expectOne('/api/simulations/7/step').flush({ generation: 5, world });
    http
      .expectOne('/api/simulations/7/network?from=5&model=life-like')
      .flush({ ...rollout, generations: [networkFrame(5)] });
    http.expectNone('/api/simulations/7/step');
    expect(component.adding()).toBe(false);
    expect(component.simulation()?.request.generations).toBe(5);
    expect(component.network()?.generations.map((frame) => frame.generation)).toEqual([
      0, 1, 2, 3, 4, 5,
    ]);
    expect(component.generation()?.generation).toBe(0);

    component.addCount.setValue(100);
    component.toggleAdding();
    component.toggleAdding();
    http.expectOne('/api/simulations/7/step').flush({ generation: 6, world });
    http.expectNone('/api/simulations/7/step');
    expect(component.adding()).toBe(false);
  });

  it('plays only as fast as the network answers', () => {
    vi.useFakeTimers();
    try {
      const rollout = lifeLike();
      http.expectOne('/api/simulations/7').flush(saved);
      http.expectOne('/api/simulations/7/network?from=0').flush(rollout);
      const world = saved.request.initial_world;
      http.expectOne('/api/simulations/7/step').flush({ generation: 3, world });
      component.selectFrame(2);
      component.togglePlay();
      vi.advanceTimersByTime(250 * 3);
      expect(component.generation()?.generation).toBe(2);
      http
        .expectOne('/api/simulations/7/network?from=3&model=life-like')
        .flush({ ...rollout, generations: [networkFrame(3)] });
      vi.advanceTimersByTime(250);
      expect(component.generation()?.generation).toBe(3);
      component.togglePlay();
    } finally {
      vi.useRealTimers();
    }
  });

  it('falls back to one grid where the network does not apply and offers a retry when it is down', () => {
    lifeLike();
    http.expectOne('/api/simulations/7').flush(saved);
    http
      .expectOne('/api/simulations/7/network?from=0')
      .flush(
        { error: 'Regula nu e de tip Game of Life.' },
        { status: 422, statusText: 'Unprocessable Entity' },
      );
    fixture.detectChanges();
    expect(component.networkStatus()).toBe('off');
    expect(fixture.nativeElement.textContent).toContain(
      'Fără comparație cu o rețea neuronală. Regula nu e de tip Game of Life.',
    );
    expect(fixture.nativeElement.querySelector('[aria-label="Grila simulării"]')).not.toBeNull();
    component.loadNetwork();
    http
      .expectOne('/api/simulations/7/network?from=0')
      .flush(
        { error: 'Rețeaua neuronală nu răspunde.' },
        { status: 503, statusText: 'Unavailable' },
      );
    fixture.detectChanges();
    expect(component.networkStatus()).toBe('error');
    expect(fixture.nativeElement.textContent).toContain('Rețeaua neuronală nu răspunde.');
    expect(fixture.nativeElement.textContent).toContain('Reîncearcă');
  });

  it('asks nothing of the networks for agents and opens the questions on demand', () => {
    saved.request.initial_world.agents = [
      { id: 1, position: { row: 0, col: 0 }, state: { type_id: 0, properties: {} } },
    ];
    http.expectOne('/api/simulations/7').flush(saved);
    http.expectNone((request) => request.url.endsWith('/network'));
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('agenții (ecosistemele) nu pot fi învățați');
    const dialogs: HTMLDialogElement[] = [...fixture.nativeElement.querySelectorAll('dialog')];
    expect(dialogs.every((dialog) => !dialog.open)).toBe(true);
    expect(dialogs[1].textContent).toContain('"seed"');
    expect(fixture.nativeElement.querySelector('app-simulation-questions')).toBeNull();
    const dialog = { showModal: vi.fn() } as unknown as HTMLDialogElement;
    component.openQuestions(dialog);
    expect(dialog.showModal).toHaveBeenCalled();
    expect(component.questionsOpened()).toBe(true);
  });

  it('colors continuous properties by their declared range', () => {
    saved.request.automaton.object_types[0].properties = {
      heat: { min_value: 0, max_value: 100, default_value: 0, integer_only: false },
    };
    http.expectOne('/api/simulations/7').flush(saved);
    component.colorProperty.setValue('heat');
    expect(component.cellColor({ type_id: 0, properties: { heat: 0 } })).not.toBe(
      component.cellColor({ type_id: 0, properties: { heat: 100 } }),
    );
    expect(component.cellColor({ type_id: 0, properties: {} })).toBe(component.typeColor(0));
  });

  it('plays saved generations at the chosen pace and stops when paused', () => {
    vi.useFakeTimers();
    try {
      saved.history = Array.from({ length: 10 }, (_, generation) => ({
        generation,
        world: saved.request.initial_world,
      }));
      saved.request.generations = 9;
      http.expectOne('/api/simulations/7').flush(saved);
      fixture.detectChanges();
      component.playDelay.setValue(80);
      component.togglePlay();
      expect(component.playing()).toBe(true);
      vi.advanceTimersByTime(80 * 3);
      expect(component.generation()?.generation).toBe(3);
      component.togglePlay();
      expect(component.playing()).toBe(false);
      vi.advanceTimersByTime(800);
      expect(component.generation()?.generation).toBe(3);
      http.expectNone('/api/simulations/7/step');
    } finally {
      vi.useRealTimers();
    }
  });

  it('pauses playback when a step fails', () => {
    vi.useFakeTimers();
    try {
      http.expectOne('/api/simulations/7').flush(saved);
      http
        .expectOne('/api/simulations/7/step')
        .flush({ error: 'Regula a eșuat' }, { status: 422, statusText: 'Unprocessable Entity' });
      component.togglePlay();
      vi.advanceTimersByTime(250);
      vi.advanceTimersByTime(250);
      const retry = http.expectOne('/api/simulations/7/step');
      retry.flush({ error: 'Regula a eșuat' }, { status: 422, statusText: 'Unprocessable Entity' });
      vi.advanceTimersByTime(250);
      expect(component.stepError()).toBe('Regula a eșuat');
      expect(component.playing()).toBe(false);
    } finally {
      vi.useRealTimers();
    }
  });

  it('draws one-row worlds as a space-time diagram and opens a generation from it', () => {
    const cell = (type_id: number) => ({ type_id, properties: {} });
    saved.request.automaton.object_types = [
      { id: 0, name: 'gol', properties: {} },
      { id: 1, name: 'viu', properties: {} },
    ];
    saved.history = [0, 1, 2].map((generation) => ({
      generation,
      world: { cells: [[cell(generation > 0 ? 1 : 0), cell(generation > 1 ? 1 : 0)]], agents: [] },
    }));
    saved.request.generations = 2;
    http.expectOne('/api/simulations/7').flush(saved);
    http
      .expectOne('/api/simulations/7/network?from=0')
      .flush({ error: 'În afara familiei.' }, { status: 422, statusText: 'Unprocessable Entity' });
    http
      .expectOne('/api/simulations/7/step')
      .flush({ generation: 3, world: { cells: [[cell(0), cell(1)]], agents: [] } });
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).not.toContain('Evoluția pe generații');
    component.showGeneration(2);
    expect(component.generation()?.generation).toBe(2);
    const diagram = component.spaceTime()!;
    expect(diagram.cells.length).toBe(4);
    expect(diagram.generations).toEqual([0, 1, 2, 3]);
    expect(component.spaceTimeDiagrams().length).toBe(1);
    expect(fixture.nativeElement.textContent).toContain('Diagramă spațiu-timp');
  });

  it('draws the network space-time diagram next to the simulator one for one-row rules', () => {
    const cell = (type_id: number) => ({ type_id, properties: {} });
    saved.request.automaton.object_types = [
      { id: 0, name: 'gol', properties: {} },
      { id: 1, name: 'viu', properties: {} },
    ];
    const rows = [
      [0, 0],
      [1, 0],
      [1, 1],
    ];
    saved.history = rows.map((row, generation) => ({
      generation,
      world: { cells: [row.map(cell)], agents: [] },
    }));
    saved.request.initial_world = saved.history[0].world;
    saved.request.generations = 2;
    http.expectOne('/api/simulations/7').flush(saved);
    http.expectOne('/api/simulations/7/network?from=0').flush({
      ...FITS,
      network: 'elementary',
      kind: 'elementary',
      model: 'Universală elementară',
      rule: 'Rule 30',
      rule_bits: '00011110',
      max_generation: 1000,
      generations: rows.map((row, generation) => ({
        generation,
        simulator: [row],
        network: [generation === 2 ? [1, 0] : row],
        mismatched_cells: generation === 2 ? 1 : 0,
      })),
    });
    http
      .expectOne('/api/simulations/7/step')
      .flush({ generation: 3, world: saved.history[2].world });
    http.expectOne('/api/simulations/7/network?from=3&model=elementary').flush({
      ...FITS,
      network: 'elementary',
      kind: 'elementary',
      model: 'Universală elementară',
      rule: 'Rule 30',
      rule_bits: '00011110',
      max_generation: 1000,
      generations: [{ generation: 3, simulator: [[1, 1]], network: [[1, 1]], mismatched_cells: 0 }],
    });
    fixture.detectChanges();
    const [simulator, network] = component.spaceTimeDiagrams();
    expect(simulator.title).toBe('Simulatorul');
    expect(network.title).toBe('Rețeaua neuronală');
    expect(network.cells.length).toBe(simulator.cells.length - 1);
    expect(network.wrong).toEqual([{ row: 2, col: 1 }]);
  });

  it('lets the user pick another fitting network and keeps the choice in the address', async () => {
    const rollout = lifeLike();
    http.expectOne('/api/simulations/7').flush(saved);
    http.expectOne('/api/simulations/7/network?from=0').flush(rollout);
    fixture.detectChanges();
    const select: HTMLSelectElement = fixture.nativeElement.querySelector(
      'select[aria-label="Rețeaua neuronală comparată cu simulatorul"]',
    );
    const options = [...select.options].map((option) => [option.textContent!.trim(), option.disabled]);
    expect(options).toEqual([
      ['Universală B/S', false],
      ['Doar Game of Life', false],
      ['Universală elementară — altă vecinătate', true],
    ]);
    expect(fixture.nativeElement.textContent).not.toContain('Antrenează o rețea nouă');

    const navigate = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
    select.value = 'game-of-life';
    select.dispatchEvent(new Event('change'));
    expect(navigate).toHaveBeenCalledWith([], expect.objectContaining({ queryParams: { model: 'game-of-life' } }));
    http
      .expectOne('/api/simulations/7/network?from=0&model=game-of-life')
      .flush({ ...rollout, network: 'game-of-life', model: 'Doar Game of Life' });
    expect(component.network()?.network).toBe('game-of-life');
  });

  it('shows the first fitting network when the address names one that does not fit', () => {
    const rollout = lifeLike();
    component.chosenNetwork.set('cyclic');
    http.expectOne('/api/simulations/7').flush(saved);
    http
      .expectOne('/api/simulations/7/network?from=0&model=cyclic')
      .flush({ error: 'Nu se potrivește.' }, { status: 422, statusText: 'Unprocessable Entity' });
    http.expectOne('/api/simulations/7/network?from=0').flush(rollout);
    expect(component.networkStatus()).toBe('ready');
    expect(component.chosenNetwork()).toBeNull();
  });

  it('says why no network fits and links to training one for the rule', () => {
    lifeLike();
    http.expectOne('/api/simulations/7').flush(saved);
    http.expectOne('/api/simulations/7/network?from=0').flush({
      ...FITS,
      available: false,
      reason: 'Nicio rețea din catalog nu se potrivește acestei reguli.',
      trainable: true,
      network: null,
      kind: null,
      comparison: null,
      model: null,
      rule: null,
      rule_bits: null,
      networks: FITS.networks.map((option) => ({ ...option, fits: false, reason: 'altă regulă' })),
      max_generation: 0,
      generations: [],
    });
    fixture.detectChanges();
    expect(component.networkStatus()).toBe('off');
    const text = fixture.nativeElement.textContent;
    expect(text).toContain('Nicio rețea din catalog nu se potrivește acestei reguli.');
    const train: HTMLAnchorElement = [...fixture.nativeElement.querySelectorAll('a')].find(
      (link: HTMLAnchorElement) => link.textContent!.includes('Antrenează o rețea nouă'),
    );
    expect(train.getAttribute('href')).toBe('/networks?train=7');
    expect(text).toContain('Toate rețelele');
    expect(fixture.nativeElement.querySelector('[aria-label="Grila simulării"]')).not.toBeNull();
  });

  it('compares rules with chances by the share of each type, in charts and a table', () => {
    lifeLike();
    http.expectOne('/api/simulations/7').flush(saved);
    http.expectOne('/api/simulations/7/network?from=0').flush({
      ...FITS,
      network: 'forest-fire',
      kind: 'table',
      comparison: 'proportions',
      model: 'Incendiu',
      rule: '2 tipuri · 8 vecini · 512 vecinătăți · cu probabilități',
      rule_bits: null,
      max_generation: 1000,
      generations: [0, 1, 2].map((generation) => ({
        generation,
        simulator: [[0, 1]],
        network: generation === 0 ? [[0, 1]] : [[1, 1]],
        mismatched_cells: generation === 0 ? 0 : 1,
      })),
    });
    fixture.detectChanges();
    const shares = component.shares();
    expect(shares.map((type) => type.name)).toEqual(['dead', 'alive']);
    expect(shares[1].rows.map((row) => [row.simulator, row.network])).toEqual([
      [0.5, 0.5],
      [0.5, 1],
      [0.5, 1],
    ]);
    expect(fixture.nativeElement.querySelectorAll('app-pair-chart').length).toBe(2);
    expect(fixture.nativeElement.querySelector('app-network-chart')).toBeNull();
    const firstRow = fixture.nativeElement.querySelector('tbody tr');
    expect(firstRow.textContent).toContain('50% / 100%');
    expect(fixture.nativeElement.textContent).toContain('Diferențe');
    expect(fixture.nativeElement.textContent).not.toContain('fiecare trage la sorți separat');
    component.selectFrame(1);
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain(
      '1 celulă diferită — firesc: fiecare trage la sorți separat',
    );
  });

  it('compares networks on values with heat maps and the error of each cell', () => {
    saved.request.automaton.object_types = [
      {
        id: 0,
        name: 'gramada',
        properties: { grains: { min_value: 0, max_value: 1000, default_value: 0, integer_only: true } },
      },
    ];
    http.expectOne('/api/simulations/7').flush(saved);
    http.expectOne('/api/simulations/7/network?from=0').flush({
      ...FITS,
      network: 'sandpile',
      kind: 'sandpile',
      comparison: 'values',
      model: 'Sandpile',
      rule: 'grains · întreagă, grămada de nisip',
      rule_bits: null,
      max_generation: 1000,
      generations: [0, 1].map((generation) => ({
        generation,
        simulator: [],
        network: [],
        mismatched_cells: generation,
        values: {
          simulator: [[4, 0]],
          network: generation === 0 ? [[4, 0]] : [[4, 2]],
          mean_error: generation,
          max_error: 2 * generation,
        },
      })),
    });
    fixture.detectChanges();
    expect(component.valueView()?.text).toBe('toate celulele la cel mult 0,5 · eroarea medie 0');
    expect(fixture.nativeElement.textContent).toContain('grains: deschis 0, închis 4');
    component.selectFrame(1);
    fixture.detectChanges();
    expect(component.valueView()?.wrong).toEqual([[false, true]]);
    expect(component.valueView()?.text).toBe('1 celulă peste 0,5 · eroarea maximă 2');
    expect(component.valueRows().map((row) => [row.simulator, row.network])).toEqual([
      [2, 2],
      [2, 3],
    ]);
    expect(fixture.nativeElement.querySelector('app-pair-chart')).not.toBeNull();
  });

  it('hides the space-time diagram for 2-D worlds', () => {
    const row = [{ type_id: 0, properties: {} }];
    saved.history = [0, 1].map((generation) => ({
      generation,
      world: { cells: [row, row], agents: [] },
    }));
    http.expectOne('/api/simulations/7').flush(saved);
    expect(component.spaceTime()).toBeNull();
  });
});
