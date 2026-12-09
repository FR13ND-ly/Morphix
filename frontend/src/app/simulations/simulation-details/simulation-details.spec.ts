import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ActivatedRoute, convertToParamMap, provideRouter, Router } from '@angular/router';
import { BehaviorSubject } from 'rxjs';
import { vi } from 'vitest';
import { AnalysisResponse, StoredSimulation } from '../simulation.models';
import { SimulationDetails } from './simulation-details';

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
    expect(fixture.nativeElement.querySelector('nav').nextElementSibling.textContent).not.toContain(
      'Se calculează',
    );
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

  it('calculates N steps through the existing in-flight request without duplicate writes', () => {
    http.expectOne('/api/simulations/7').flush(saved);
    const pending = http.expectOne('/api/simulations/7/step');
    component.bulkCount.setValue(4);
    component.advanceMany();
    component.advanceMany();
    expect(component.bulkTarget()).toBe(4);
    http.expectNone('/api/simulations/7/step');
    pending.flush({ generation: 2, world: saved.request.initial_world });
    for (let generation = 2; generation < 4; generation++) {
      const step = http.expectOne('/api/simulations/7/step');
      expect(step.request.body).toEqual({ generation });
      step.flush({ generation: generation + 1, world: saved.request.initial_world });
    }
    expect(component.generation()?.generation).toBe(4);
    expect(component.bulkTarget()).toBeNull();
    expect(component.advancing()).toBe(false);
  });

  it('calculates N steps without keeping intermediate worlds', () => {
    saved.request.save_history = false;
    saved.history = [saved.history[1]];
    http.expectOne('/api/simulations/7').flush(saved);
    component.bulkCount.setValue(3);
    component.advanceMany();
    for (let generation = 1; generation < 4; generation++) {
      const step = http.expectOne('/api/simulations/7/step');
      expect(step.request.body).toEqual({ generation });
      step.flush({ generation: generation + 1, world: saved.request.initial_world });
    }
    expect(component.generation()?.generation).toBe(4);
    expect(component.simulation()?.history.length).toBe(1);
    expect(component.advancing()).toBe(false);
    http.expectNone('/api/simulations/7/step');
  });

  it('stops a batch after the current request and allows retry after an error', () => {
    http.expectOne('/api/simulations/7').flush(saved);
    component.bulkCount.setValue(10);
    component.advanceMany();
    const pending = http.expectOne('/api/simulations/7/step');
    component.stopAdvance();
    pending.flush({ generation: 2, world: saved.request.initial_world });
    http.expectNone('/api/simulations/7/step');
    expect(component.bulkTarget()).toBeNull();
    expect(component.generation()?.generation).toBe(1);
    component.advanceMany();
    http
      .expectOne('/api/simulations/7/step')
      .flush({ error: 'Conflict' }, { status: 409, statusText: 'Conflict' });
    expect(component.advancing()).toBe(false);
    expect(component.bulkTarget()).toBeNull();
    expect(component.stepError()).toBe('Conflict');
  });

  it('rejects invalid batch sizes before writing', () => {
    saved.request.save_history = false;
    saved.history = [saved.history[1]];
    http.expectOne('/api/simulations/7').flush(saved);
    for (const value of [0, -1, 1.5, Number.MAX_SAFE_INTEGER + 1]) {
      component.bulkCount.setValue(value);
      component.advanceMany();
      expect(component.stepError()).toContain('întreg pozitiv');
    }
    http.expectNone('/api/simulations/7/step');
  });

  function analysisResult(): AnalysisResponse {
    return {
      generation: 10,
      world: { cells: [[{ type_id: 0, properties: {} }]], agents: [] },
      type_id: 0,
      cell_count: 1,
      agent_count: 0,
      deterministic: true,
      stable_from: 0,
      repetition: { first_generation: 0, repeated_generation: 1, period: 1, proven_cycle: true },
      repetition_search_complete: true,
      pattern: { found_at: 0, position: { row: 0, col: 0 }, absence_proven: false },
      prediction: null,
      prediction_error: null,
    };
  }

  it('analyzes from the original world and previews N without advancing the stored run', () => {
    http.expectOne('/api/simulations/7').flush(saved);
    const pending = http.expectOne('/api/simulations/7/step');
    component.analysisForm.patchValue({ generation: 10, pattern: '0', compare_prediction: true });
    component.analyze();
    component.analyze();
    const analysis = http.expectOne('/api/simulations/7/analyze');
    expect(analysis.request.body).toEqual({
      generation: 10,
      type_id: 0,
      pattern: [[0]],
      compare_prediction: true,
    });
    analysis.flush(analysisResult());
    expect(component.simulation()?.request.generations).toBe(1);
    component.showAnalysis();
    expect(component.generation()?.generation).toBe(10);
    pending.flush({ generation: 2, world: saved.request.initial_world });
    http.expectNone('/api/simulations/7/step');
    component.next();
    expect(component.generation()?.generation).toBe(10);
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('Stabilizare dovedită de la generația 0');
    component.returnToSaved();
    expect(component.generation()?.generation).toBe(0);
    expect(component.simulation()?.request.generations).toBe(2);
  });

  it('reports bounded random results without claiming a proof', () => {
    http.expectOne('/api/simulations/7').flush(saved);
    const result = analysisResult();
    result.deterministic = false;
    result.stable_from = null;
    result.repetition!.proven_cycle = false;
    result.pattern = { found_at: null, position: null, absence_proven: false };
    result.prediction_error = 'Model unavailable';
    component.analysis.set(result);
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('Repetare observată, fără dovadă de ciclu');
    expect(fixture.nativeElement.textContent).toContain('Nu rezultă că nu va apărea ulterior');
    expect(fixture.nativeElement.textContent).toContain('Model unavailable');
  });

  it('validates analysis inputs and keeps the original grid after errors', () => {
    http.expectOne('/api/simulations/7').flush(saved);
    component.analysisForm.controls.generation.setValue(1001);
    component.analyze();
    http.expectNone('/api/simulations/7/analyze');
    component.analysisForm.patchValue({ generation: 10, pattern: '0 1 / 0' });
    component.analyze();
    expect(component.analysisError()).toContain('rânduri egale');
    component.analysisForm.controls.pattern.setValue('');
    component.analyze();
    http
      .expectOne('/api/simulations/7/analyze')
      .flush({ error: 'Budget exceeded' }, { status: 422, statusText: 'Invalid' });
    expect(component.analysisError()).toBe('Budget exceeded');
    expect(component.analyzing()).toBe(false);
    expect(component.generation()?.generation).toBe(0);
  });

  it('cancels obsolete analysis on navigation and on deletion confirmation', () => {
    http.expectOne('/api/simulations/7').flush(saved);
    component.analyze();
    const obsolete = http.expectOne('/api/simulations/7/analyze');
    params.next(convertToParamMap({ id: '8' }));
    expect(obsolete.cancelled).toBe(true);
    http.expectOne('/api/simulations/8').flush({ ...saved, id: 8 });
    component.analyze();
    const deleting = http.expectOne('/api/simulations/8/analyze');
    component.askDelete();
    expect(deleting.cancelled).toBe(true);
    expect(component.analyzing()).toBe(false);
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

  it('can search the complete displayed world without a JSON editor', () => {
    http.expectOne('/api/simulations/7').flush(saved);
    component.selectFrame(1);
    component.analysisForm.patchValue({ generation: 10, use_current_world: true });
    component.analyze();
    const request = http.expectOne('/api/simulations/7/analyze');
    expect(request.request.body.target_world).toEqual(saved.history[1].world);
    expect(request.request.body.pattern).toBeUndefined();
    const result = analysisResult();
    result.pattern = {
      full_configuration: true,
      found_at: 1,
      position: null,
      absence_proven: false,
    };
    request.flush(result);
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('Configurație găsită prima dată');
    component.analysisForm.controls.pattern.setValue('0');
    component.analyze();
    http.expectNone('/api/simulations/7/analyze');
    expect(component.analysisError()).toContain('fără a le combina');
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

  it('pauses playback when a step fails or a preview is opened', () => {
    vi.useFakeTimers();
    try {
      http.expectOne('/api/simulations/7').flush(saved);
      http.expectOne('/api/simulations/7/step').flush(
        { error: 'Regula a eșuat' },
        { status: 422, statusText: 'Unprocessable Entity' },
      );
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

  it('charts each type over the saved generations and opens a generation from the chart', () => {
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
      .expectOne('/api/simulations/7/step')
      .flush({ generation: 3, world: { cells: [[cell(0), cell(1)]], agents: [] } });
    fixture.detectChanges();
    expect(component.population()).toEqual({
      x: [0, 1, 2, 3],
      series: [{ name: 'viu', values: [0, 1, 2, 1] }],
    });
    expect(fixture.nativeElement.textContent).toContain('Evoluția pe generații');
    // The analysis counts the first non-background type by default.
    expect(component.analysisForm.controls.type_id.value).toBe(1);
    component.showGeneration(2);
    expect(component.generation()?.generation).toBe(2);
    // One-row worlds also get a space-time diagram: one rect per live cell, plus row targets.
    const diagram = component.spaceTime()!;
    expect(diagram.cells.length).toBe(4);
    expect(diagram.generations).toEqual([0, 1, 2, 3]);
    expect(fixture.nativeElement.textContent).toContain('Diagramă spațiu-timp');
  });

  it('hides the population chart for constant counts and the diagram for 2-D worlds', () => {
    const row = [{ type_id: 0, properties: {} }];
    saved.history = [0, 1].map((generation) => ({
      generation,
      world: { cells: [row, row], agents: [] },
    }));
    http.expectOne('/api/simulations/7').flush(saved);
    expect(component.population()).toBeNull();
    expect(component.spaceTime()).toBeNull();
  });
});
