import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { provideRouter, Router } from '@angular/router';
import { vi } from 'vitest';
import { SimulationCreate } from './simulation-create';
import {
  Initialization,
  InterpretationResponse,
  SimulationPreparationRequest,
  SimulationRequest,
} from '../simulation.models';

describe('SimulationCreate', () => {
  let component: SimulationCreate;
  let fixture: ComponentFixture<SimulationCreate>;
  let http: HttpTestingController;
  const request: SimulationRequest = {
    automaton: {
      name: 'Game of Life',
      object_types: [{ id: 0, name: 'Gol', properties: {} }],
      neighborhood: { offsets: [[0, 1]] },
      boundary: { kind: 'wrap' },
      rules: [],
    },
    initial_world: { cells: [[{ type_id: 0, properties: {} }]], agents: [] },
    generations: 10,
    seed: 42,
    save_history: true,
  };
  const startedRequest = { ...request, generations: 0, save_history: true };

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [SimulationCreate],
      providers: [provideHttpClient(), provideHttpClientTesting(), provideRouter([])],
    }).compileComponents();
    fixture = TestBed.createComponent(SimulationCreate);
    component = fixture.componentInstance;
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => {
    http.match('/api/networks/match');
    http.verify();
    vi.restoreAllMocks();
  });

  function loadExample() {
    component.loadExample();
    http.expectOne('/api/simulations/examples/game-of-life').flush(request);
  }

  function readyResponse(
    initialization: Initialization = {
      kind: 'random',
      cells: [{ type_id: 0, weight: 1 }],
      agents: [],
    },
  ) {
    return {
      status: 'ready' as const,
      summary: 'Modelul interpretat folosește celule goale.',
      automaton: {
        ...request.automaton,
        rules: [
          {
            target: 'cell' as const,
            condition: { kind: 'always' as const },
            probability: 1,
            actions: [{ kind: 'set_type' as const, type_id: 0 }],
          },
        ],
      },
      initialization,
    };
  }

  function interpretResponse(response: InterpretationResponse = readyResponse()) {
    component.description.setValue('O lume cu celule și reguli.');
    component.interpret();
    http.expectOne('/api/automata/interpret').flush(response);
  }

  function flushPreparation() {
    const call = http.expectOne('/api/simulations/prepare');
    const body = call.request.body as SimulationPreparationRequest;
    const prepared: SimulationRequest = {
      ...startedRequest,
      automaton: body.automaton,
      seed: body.seed,
      save_history: body.save_history ?? true,
      initial_world:
        body.initialization.kind === 'fixed'
          ? body.initialization.world
          : startedRequest.initial_world,
    };
    call.flush(prepared);
    return prepared;
  }

  it('offers description input and examples and requires a definition before running', () => {
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('input[type="file"]')).toBeNull();
    expect(fixture.nativeElement.querySelector('textarea#description')).not.toBeNull();
    expect(fixture.nativeElement.textContent).toContain('Parser local în română sau engleză');
    expect(component.configuration()).toBeNull();
    component.run();
    component.validate();
    http.expectNone('/api/simulations/run');
    http.expectNone('/api/simulations/validate');
  });

  it('fills a ready description and interprets it with one click', () => {
    fixture.detectChanges();
    const buttons = [...fixture.nativeElement.querySelectorAll('section button')] as HTMLButtonElement[];
    const rule30 = buttons.find((button) => button.textContent?.trim().startsWith('Rule 30'))!;
    expect(buttons.length).toBe(component.descriptionExamples.length);
    expect(rule30.textContent).toContain('Universală elementară · 00011110');
    rule30.click();
    const call = http.expectOne('/api/automata/interpret');
    expect(call.request.body.description).toContain('Vecinătate: (0,-1),(0,1)');
    expect(component.description.value).toBe(call.request.body.description);
    call.flush(readyResponse());
    expect(component.readyInterpretation()).not.toBeNull();
  });

  it('lets the user pick a fitting network, or train a new one', () => {
    component.description.setValue('Tipuri: gol, viu');
    component.interpret();
    http.expectOne('/api/automata/interpret').flush(readyResponse());
    fixture.detectChanges();
    const line = () =>
      [...fixture.nativeElement.querySelectorAll('dt')]
        .find((term: HTMLElement) => term.textContent === 'Rețea neuronală')!
        .nextElementSibling!.textContent!.trim();
    expect(line()).toBe('se caută în catalog…');
    http.expectOne('/api/networks/match').flush({
      network: { id: 'life-like', name: 'Universală B/S', fits: true, reason: null },
      rule: 'B3/S23',
      rule_bits: '000100000 001100000',
      reason: null,
      trainable: true,
      table: null,
      networks: [
        { id: 'life-like', name: 'Universală B/S', fits: true, reason: null },
        { id: 'game-of-life', name: 'Doar Game of Life', fits: true, reason: null },
        { id: 'cyclic', name: 'Automat ciclic', fits: false, reason: 'altă regulă' },
      ],
    });
    fixture.detectChanges();
    const select: HTMLSelectElement = fixture.nativeElement.querySelector(
      'select[aria-label="Rețeaua neuronală comparată cu simulatorul"]',
    );
    expect([...select.options].map((option) => [option.textContent!.trim(), option.disabled])).toEqual([
      ['Universală B/S · B3/S23', false],
      ['Doar Game of Life', false],
      ['Automat ciclic — altă regulă', true],
    ]);
    expect(component.selectedNetwork()).toBe('life-like');
    select.value = 'game-of-life';
    select.dispatchEvent(new Event('change'));
    expect(component.selectedNetwork()).toBe('game-of-life');
    expect(fixture.nativeElement.querySelector('app-network-training')).toBeNull();

    const train = [...fixture.nativeElement.querySelectorAll('button')].find(
      (button: HTMLButtonElement) => button.textContent!.trim() === 'Antrenează o rețea nouă',
    ) as HTMLButtonElement;
    train.click();
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('Va apărea în listă');
    expect(fixture.nativeElement.querySelector('app-network-training')).not.toBeNull();

    const navigate = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
    component.run();
    flushPreparation();
    http.expectOne('/api/simulations/run').flush({ id: 9, seed: 42, history: [] });
    expect(navigate).toHaveBeenCalledWith(['/simulations', 9], {
      queryParams: { model: 'game-of-life' },
    });

    component.description.setValue('Tipuri: s0, s1, s2');
    component.interpret();
    http.expectOne('/api/automata/interpret').flush(readyResponse());
    fixture.detectChanges();
    http.expectOne('/api/networks/match').flush({
      network: null,
      rule: null,
      rule_bits: null,
      reason: 'Nicio rețea din catalog nu se potrivește acestei reguli.',
      trainable: true,
      table: '2 tipuri · 8 vecini · 512 vecinătăți',
      networks: [],
    });
    fixture.detectChanges();
    expect(line()).toContain('Nicio rețea din catalog nu se potrivește');
    expect(fixture.nativeElement.textContent).toContain('Tabelul ei: 2 tipuri · 8 vecini · 512 vecinătăți.');
    expect(fixture.nativeElement.querySelector('app-network-training').textContent).toContain(
      'Antrenează rețeaua',
    );
  });

  it('loads an example and shows its name and run parameters', () => {
    loadExample();
    fixture.detectChanges();
    expect(component.configuration()).toEqual(request);
    expect(fixture.nativeElement.querySelector('#configuration-name').textContent).toBe('Game of Life');
    expect(fixture.nativeElement.querySelector('#generations')).toBeNull();
    expect(component.parameters.controls.randomize.value).toBe(true);
    expect(component.source()).toBe('Game of Life');
  });

  it('clears validation when another example is selected', () => {
    loadExample();
    component.validate();
    flushPreparation();
    http.expectOne('/api/simulations/validate').flush({ valid: true });
    expect(component.validated()).toBe(true);
    component.example.setValue('diffusion');
    component.loadExample();
    expect(component.validated()).toBe(false);
    expect(component.configuration()).toBeNull();
    http.expectOne('/api/simulations/examples/diffusion').flush(request);
  });

  it('does not run the previous configuration if loading another example fails', () => {
    loadExample();
    component.example.setValue('diffusion');
    component.loadExample();
    http
      .expectOne('/api/simulations/examples/diffusion')
      .flush({ error: 'Example not found' }, { status: 404, statusText: 'Not Found' });
    component.run();
    http.expectNone('/api/simulations/run');
    expect(component.error()).toBe('Example not found');
    expect(component.configuration()).toBeNull();
  });

  it('prevents duplicate runs and opens the saved result', () => {
    loadExample();
    const navigate = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
    component.run();
    component.run();
    flushPreparation();
    const call = http.expectOne('/api/simulations/run');
    expect(call.request.body).toEqual(startedRequest);
    call.flush({ id: 9, seed: 42, history: [] });
    expect(navigate).toHaveBeenCalledWith(['/simulations', 9]);
  });

  it('keeps the loaded configuration after a runtime rejection', () => {
    loadExample();
    component.run();
    flushPreparation();
    http
      .expectOne('/api/simulations/run')
      .flush({ error: 'Invalid generated value' }, { status: 422, statusText: 'Invalid' });
    expect(component.configuration()).toEqual(request);
    expect(component.error()).toBe('Invalid generated value');
    expect(component.busy()).toBeNull();
  });

  it('cancels validation when leaving the creation page', () => {
    loadExample();
    component.validate();
    flushPreparation();
    const obsolete = http.expectOne('/api/simulations/validate');
    fixture.destroy();
    expect(obsolete.cancelled).toBe(true);
  });

  it('lets the user disable intermediate history before validation and running', () => {
    loadExample();
    fixture.detectChanges();
    const history: HTMLInputElement = fixture.nativeElement.querySelector('#save-history');
    expect(history.checked).toBe(true);
    history.checked = false;
    history.dispatchEvent(new Event('change'));
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('Se va păstra doar generația curentă');
    component.validate();
    const prepared = flushPreparation();
    expect(prepared.save_history).toBe(false);
    const validation = http.expectOne('/api/simulations/validate');
    expect(validation.request.body.save_history).toBe(false);
    validation.flush({ valid: true });
    component.run();
    flushPreparation();
    const run = http.expectOne('/api/simulations/run');
    expect(run.request.body.save_history).toBe(false);
    run.flush({ error: 'Temporary error' }, { status: 500, statusText: 'Error' });
  });

  it('preserves the history setting supplied by an example', () => {
    component.loadExample();
    http
      .expectOne('/api/simulations/examples/game-of-life')
      .flush({ ...request, save_history: false });
    fixture.detectChanges();
    const history: HTMLInputElement = fixture.nativeElement.querySelector('#save-history');
    expect(history.checked).toBe(false);
    expect(component.parameters.controls.saveHistory.value).toBe(false);
  });

  it('starts at generation zero with the edited seed and retains every future step', () => {
    loadExample();
    fixture.detectChanges();
    const seed: HTMLInputElement = fixture.nativeElement.querySelector('#seed');
    seed.value = '123';
    seed.dispatchEvent(new Event('input'));
    component.validate();
    flushPreparation();
    const validation = http.expectOne('/api/simulations/validate');
    expect(validation.request.body).toEqual({
      ...request,
      generations: 0,
      seed: 123,
      save_history: true,
    });
    validation.flush({ valid: true });
    component.run();
    flushPreparation();
    const run = http.expectOne('/api/simulations/run');
    expect(run.request.body).toEqual(validation.request.body);
    run.flush({ error: 'Temporary error' }, { status: 500, statusText: 'Error' });
    expect(request.generations).toBe(10);
    expect(request.seed).toBe(42);
  });

  it('generates a safe random seed through the button and clears previous validation', () => {
    loadExample();
    component.validate();
    flushPreparation();
    http.expectOne('/api/simulations/validate').flush({ valid: true });
    const random = vi
      .spyOn(crypto, 'getRandomValues')
      .mockReturnValue(new Uint32Array([4000000000]));
    fixture.detectChanges();
    const button = Array.from(
      fixture.nativeElement.querySelectorAll('button') as NodeListOf<HTMLButtonElement>,
    ).find((button) => button.textContent?.includes('Seed aleatoriu'))!;
    button.click();
    fixture.detectChanges();
    expect(random).toHaveBeenCalledOnce();
    expect(component.parameters.controls.seed.value).toBe(4000000000);
    expect(fixture.nativeElement.querySelector('#seed').value).toBe('4000000000');
    expect(component.validated()).toBe(false);
    component.validate();
    flushPreparation();
    const validation = http.expectOne('/api/simulations/validate');
    expect(validation.request.body.seed).toBe(4000000000);
    validation.flush({ valid: true });
  });

  it.each([{ seed: -1 }, { seed: 0.5 }, { seed: Number.MAX_SAFE_INTEGER + 1 }])(
    'rejects invalid parameters before making a request: %j',
    (parameters) => {
      loadExample();
      component.parameters.patchValue(parameters);
      component.run();
      component.validate();
      http.expectNone('/api/simulations/run');
      http.expectNone('/api/simulations/validate');
      expect(component.error()).toContain('număr întreg');
    },
  );

  it('allows zero generations and the largest exactly represented seed', () => {
    loadExample();
    component.parameters.patchValue({ seed: Number.MAX_SAFE_INTEGER });
    component.validate();
    flushPreparation();
    const validation = http.expectOne('/api/simulations/validate');
    expect(validation.request.body.generations).toBe(0);
    expect(validation.request.body.seed).toBe(Number.MAX_SAFE_INTEGER);
    validation.flush({ valid: true });
  });

  it('preserves the initial pattern and uses independent default states for added cells', () => {
    const original: SimulationRequest = {
      ...request,
      automaton: {
        ...request.automaton,
        object_types: [
          {
            id: 4,
            name: 'Temperatură',
            properties: {
              temperature: {
                default_value: 20.5,
                min_value: 0,
                max_value: 100,
                integer_only: false,
              },
            },
          },
        ],
      },
      initial_world: { cells: [[{ type_id: 4, properties: { temperature: 80 } }]], agents: [] },
    };
    component.loadExample();
    http.expectOne('/api/simulations/examples/game-of-life').flush(original);
    component.parameters.controls.randomize.setValue(false);
    component.validate();
    flushPreparation();
    http.expectOne('/api/simulations/validate').flush({ valid: true });
    component.editGridSize();
    component.gridSize.setValue({ rows: 2, columns: 3 });
    component.applyGridSize();
    const cells = component.configuration()!.initial_world.cells;
    expect(cells.map((row) => row.length)).toEqual([3, 3]);
    expect(cells[0][0].properties['temperature']).toBe(80);
    expect(cells[0][1]).toEqual({ type_id: 4, properties: { temperature: 20.5 } });
    expect(cells[0][1]).not.toBe(cells[0][2]);
    expect(cells[0][1].properties).not.toBe(cells[1][1].properties);
    expect(original.initial_world.cells).toEqual([
      [{ type_id: 4, properties: { temperature: 80 } }],
    ]);
    expect(component.editingGrid()).toBe(false);
    expect(component.validated()).toBe(false);
    component.validate();
    flushPreparation();
    const validation = http.expectOne('/api/simulations/validate');
    expect(validation.request.body.initial_world.cells).toEqual(cells);
    validation.flush({ valid: true });
  });

  it('refuses shrinking past agents and preserves every agent when resizing succeeds', () => {
    const agents = [{ id: 7, position: { row: 0, col: 2 }, state: { type_id: 0, properties: {} } }];
    component.loadExample();
    http.expectOne('/api/simulations/examples/game-of-life').flush({
      ...request,
      initial_world: {
        cells: [
          [
            { type_id: 0, properties: {} },
            { type_id: 0, properties: {} },
            { type_id: 0, properties: {} },
          ],
        ],
        agents,
      },
    });
    const original = component.configuration();
    component.editGridSize();
    component.gridSize.setValue({ rows: 1, columns: 2 });
    component.applyGridSize();
    expect(component.configuration()).toBe(original);
    expect(component.editingGrid()).toBe(true);
    expect(component.error()).toContain('ar elimina agenți');
    component.gridSize.setValue({ rows: 2, columns: 3 });
    component.applyGridSize();
    expect(component.configuration()!.initial_world.agents).toEqual(agents);
    component.editGridSize();
    component.gridSize.setValue({ rows: 1, columns: 3 });
    component.applyGridSize();
    expect(component.configuration()!.initial_world.cells.length).toBe(1);
    expect(component.configuration()!.initial_world.agents).toEqual(agents);
  });

  it('cancels pending dimensions without changing the configuration or running it', () => {
    loadExample();
    const original = component.configuration();
    component.editGridSize();
    component.gridSize.setValue({ rows: 10, columns: 10 });
    component.run();
    component.validate();
    http.expectNone('/api/simulations/run');
    http.expectNone('/api/simulations/validate');
    component.cancelGridSize();
    expect(component.configuration()).toBe(original);
    expect(component.editingGrid()).toBe(false);
  });

  it.each([0, -1, 1.5, 100001])(
    'rejects invalid grid dimension %s without replacing the world',
    (rows) => {
      loadExample();
      const original = component.configuration();
      component.editGridSize();
      component.gridSize.setValue({ rows, columns: 2 });
      component.applyGridSize();
      expect(component.configuration()).toBe(original);
      expect(component.error()).toContain('numere întregi pozitive');
    },
  );

  it('limits one world before allocation without reserving a fixed number of generations', () => {
    loadExample();
    const original = component.configuration();
    component.editGridSize();
    component.gridSize.setValue({ rows: 100000, columns: 100000 });
    component.applyGridSize();
    expect(component.configuration()).toBe(original);
    expect(component.error()).toContain('limita de dimensiune');
    component.gridSize.setValue({ rows: 100, columns: 100 });
    component.applyGridSize();
    expect(component.configuration()!.initial_world.cells.length).toBe(100);
    expect(component.configuration()!.initial_world.cells[0].length).toBe(100);
    expect(component.error()).toBe('');
  });

  it('resets edited parameters and dimensions when loading another example', () => {
    loadExample();
    component.parameters.patchValue({ seed: 789 });
    component.editGridSize();
    component.example.setValue('diffusion');
    component.loadExample();
    http.expectOne('/api/simulations/examples/diffusion').flush(request);
    expect(component.parameters.getRawValue()).toEqual({
      seed: 42,
      randomize: true,
      saveHistory: true,
    });
    expect(component.configuration()).toEqual(request);
    expect(component.editingGrid()).toBe(false);
  });

  it('sends settings to Rust and forwards the returned world unchanged to validation and execution', () => {
    const original: SimulationRequest = {
      ...request,
      automaton: {
        ...request.automaton,
        object_types: [
          {
            id: 0,
            name: 'Teren',
            properties: {
              heat: { default_value: 0, min_value: 0, max_value: 100, integer_only: true },
            },
          },
        ],
      },
      initial_world: {
        cells: [
          [
            { type_id: 0, properties: { heat: 10 } },
            { type_id: 0, properties: { heat: 30 } },
          ],
        ],
        agents: [
          { id: 7, position: { row: 0, col: 1 }, state: { type_id: 0, properties: { heat: 100 } } },
        ],
      },
    };
    component.loadExample();
    http.expectOne('/api/simulations/examples/game-of-life').flush(original);
    component.parameters.controls.seed.setValue(123);
    const expectedPreparation: SimulationPreparationRequest = {
      automaton: original.automaton,
      initialization: {
        kind: 'random',
        cells: [{ type_id: 0, weight: 100, properties: { heat: { min: 10, max: 100 } } }],
        agents: [
          { type_id: 0, count: 1, cell_type: 0, properties: { heat: { min: 10, max: 100 } } },
        ],
      },
      rows: 1,
      columns: 2,
      seed: 123,
      save_history: true,
    };
    const backendWorld: SimulationRequest = {
      ...original,
      generations: 0,
      seed: 123,
      initial_world: {
        cells: [
          [
            { type_id: 0, properties: { heat: 66 } },
            { type_id: 0, properties: { heat: 42 } },
          ],
        ],
        agents: [
          { id: 1, position: { row: 0, col: 0 }, state: { type_id: 0, properties: { heat: 70 } } },
        ],
      },
    };
    component.validate();
    const firstPreparation = http.expectOne('/api/simulations/prepare');
    expect(firstPreparation.request.body).toEqual(expectedPreparation);
    http.expectNone('/api/simulations/validate');
    firstPreparation.flush(backendWorld);
    const validation = http.expectOne('/api/simulations/validate');
    expect(validation.request.body).toEqual(backendWorld);
    validation.flush({ valid: true });
    component.run();
    const secondPreparation = http.expectOne('/api/simulations/prepare');
    expect(secondPreparation.request.body).toEqual(expectedPreparation);
    secondPreparation.flush(backendWorld);
    const run = http.expectOne('/api/simulations/run');
    expect(run.request.body).toEqual(backendWorld);
    run.flush({ error: 'Temporary error' }, { status: 500, statusText: 'Error' });
    expect(component.configuration()).toEqual(original);

    component.parameters.controls.randomize.setValue(false);
    component.validate();
    const fixedPreparation = http.expectOne('/api/simulations/prepare');
    expect(fixedPreparation.request.body.initialization).toEqual({
      kind: 'fixed',
      world: original.initial_world,
    });
    const fixedWorld = { ...original, generations: 0, seed: 123 };
    fixedPreparation.flush(fixedWorld);
    const fixedValidation = http.expectOne('/api/simulations/validate');
    expect(fixedValidation.request.body).toEqual(fixedWorld);
    fixedValidation.flush({ valid: true });
  });

  it('applies initialization controls and rejects all-zero weights before HTTP validation', () => {
    loadExample();
    fixture.detectChanges();
    const weight: HTMLInputElement = fixture.nativeElement.querySelector('#weight-0');
    weight.value = '0';
    weight.dispatchEvent(new Event('input'));
    component.validate();
    http.expectNone('/api/simulations/validate');
    expect(component.error()).toContain('Cel puțin un tip');
    component.parameters.controls.randomize.setValue(false);
    component.validate();
    flushPreparation();
    http.expectOne('/api/simulations/validate').flush({ valid: true });
  });

  it('keeps the form busy through preparation and execution and blocks duplicate actions', () => {
    loadExample();
    vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
    component.run();
    expect(component.busy()).toBe('running');
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('#seed').matches(':disabled')).toBe(true);
    component.run();
    component.validate();
    http.expectNone('/api/simulations/run');
    http.expectNone('/api/simulations/validate');
    flushPreparation();
    const run = http.expectOne('/api/simulations/run');
    expect(component.busy()).toBe('running');
    component.run();
    component.validate();
    http.expectNone('/api/simulations/prepare');
    run.flush({ id: 9, seed: 42, history: [] });
    expect(component.busy()).toBeNull();
  });

  for (const action of ['validate', 'run'] as const) {
    it(
      'keeps settings and stops downstream requests when preparation fails during ' + action,
      () => {
        loadExample();
        component[action]();
        http
          .expectOne('/api/simulations/prepare')
          .flush(
            { error: 'Not enough permitted positions' },
            { status: 422, statusText: 'Invalid' },
          );
        expect(component.configuration()).toEqual(request);
        expect(component.error()).toBe('Not enough permitted positions');
        expect(component.busy()).toBeNull();
        expect(component.validated()).toBe(false);
        http.expectNone('/api/simulations/validate');
        http.expectNone('/api/simulations/run');
      },
    );
  }

  it('cancels pending preparation when leaving the page', () => {
    loadExample();
    component.run();
    const preparation = http.expectOne('/api/simulations/prepare');
    fixture.destroy();
    expect(preparation.cancelled).toBe(true);
    http.expectNone('/api/simulations/run');
  });

  it('cancels pending execution after preparation when leaving the page', () => {
    loadExample();
    component.run();
    flushPreparation();
    const run = http.expectOne('/api/simulations/run');
    fixture.destroy();
    expect(run.cancelled).toBe(true);
  });

  it.each(['', ' \n\t '])('rejects an empty description before HTTP: %j', (description) => {
    loadExample();
    component.description.setValue(description);
    component.interpret();
    expect(component.error()).toContain('Scrie o descriere');
    expect(component.description.touched).toBe(true);
    expect(component.automaton()).toBeNull();
    http.expectNone('/api/automata/interpret');
  });

  it('renders the summary and readable rules and allows parameters before generating a world', () => {
    interpretResponse();
    fixture.detectChanges();
    expect(component.configuration()).toBeNull();
    expect(component.automaton()?.name).toBe('Game of Life');
    expect(component.dimensions()).toEqual({ rows: 20, columns: 20 });
    expect(component.parameters.controls.seed.value).toBe(42);
    expect(fixture.nativeElement.querySelector('#interpretation-summary').textContent).toContain(
      'celule goale',
    );
    expect(fixture.nativeElement.textContent).toContain('Reguli interpretate');
    expect(fixture.nativeElement.textContent).toContain('Probabilitate: 100%');
    expect(fixture.nativeElement.querySelector('#weight-0')).toBeNull();
    expect(fixture.nativeElement.querySelector('#seed').matches(':disabled')).toBe(false);
    http.expectNone('/api/simulations/prepare');
  });

  it('submits the description through the rendered form button', () => {
    fixture.detectChanges();
    const textarea: HTMLTextAreaElement = fixture.nativeElement.querySelector('#description');
    textarea.value = 'O descriere trimisă din formular.';
    textarea.dispatchEvent(new Event('input'));
    fixture.nativeElement.querySelector('form button[type="submit"]').click();
    const call = http.expectOne('/api/automata/interpret');
    expect(call.request.body).toEqual({ description: textarea.value });
    call.flush(readyResponse());
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('#interpretation-summary').textContent).toContain(
      'celule goale',
    );
  });

  it('preserves interpreted groups exactly when preparing, validating and starting', () => {
    const response = readyResponse({
      kind: 'random',
      cells: [
        { type_id: 0, weight: 3, properties: { heat: { min: 10, max: 20 } } },
        { type_id: 0, weight: 7, properties: { heat: { min: 80, max: 90 } } },
      ],
      agents: [{ type_id: 0, count: 1, cell_type: 0, properties: { heat: { min: 42, max: 42 } } }],
    });
    response.automaton.object_types = [
      {
        id: 0,
        name: 'Teren',
        properties: {
          heat: { default_value: 0, min_value: 0, max_value: 100, integer_only: false },
        },
      },
    ];
    const original = structuredClone(response);
    interpretResponse(response);
    component.editGridSize();
    component.gridSize.setValue({ rows: 4, columns: 5 });
    component.applyGridSize();
    component.parameters.controls.seed.setValue(123);
    component.validate();
    const prepare = http.expectOne('/api/simulations/prepare');
    expect(prepare.request.body).toEqual({
      automaton: response.automaton,
      initialization: response.initialization,
      rows: 4,
      columns: 5,
      seed: 123,
      save_history: true,
    });
    const prepared: SimulationRequest = {
      automaton: response.automaton,
      generations: 0,
      seed: 123,
      save_history: true,
      initial_world: {
        cells: Array.from({ length: 4 }, () =>
          Array.from({ length: 5 }, () => ({ type_id: 0, properties: { heat: 85 } })),
        ),
        agents: [
          { id: 1, position: { row: 0, col: 0 }, state: { type_id: 0, properties: { heat: 42 } } },
        ],
      },
    };
    prepare.flush(prepared);
    const validation = http.expectOne('/api/simulations/validate');
    expect(validation.request.body).toEqual(prepared);
    validation.flush({ valid: true });
    const navigate = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
    component.run();
    const secondPrepare = http.expectOne('/api/simulations/prepare');
    expect(secondPrepare.request.body).toEqual(prepare.request.body);
    secondPrepare.flush(prepared);
    const run = http.expectOne('/api/simulations/run');
    expect(run.request.body).toEqual(prepared);
    run.flush({ id: 9, seed: 123, history: [] });
    expect(navigate).toHaveBeenCalledWith(['/simulations', 9]);
    expect(response).toEqual(original);
  });

  it('preserves and explicitly resizes interpreted fixed worlds with their agent IDs', () => {
    const world = {
      cells: [[{ type_id: 0, properties: {} }]],
      agents: [{ id: 7, position: { row: 0, col: 0 }, state: { type_id: 0, properties: {} } }],
    };
    interpretResponse(readyResponse({ kind: 'fixed', world }));
    expect(component.dimensions()).toEqual({ rows: 1, columns: 1 });
    expect(component.parameters.controls.randomize.value).toBe(false);
    component.editGridSize();
    component.gridSize.setValue({ rows: 2, columns: 3 });
    component.applyGridSize();
    expect(component.fixedWorld()?.cells.map((row) => row.length)).toEqual([3, 3]);
    expect(world.cells.length).toBe(1);
    component.validate();
    const prepare = http.expectOne('/api/simulations/prepare');
    expect(prepare.request.body.initialization).toEqual({
      kind: 'fixed',
      world: component.fixedWorld(),
    });
    const prepared = {
      ...startedRequest,
      automaton: component.automaton()!,
      initial_world: component.fixedWorld()!,
    };
    prepare.flush(prepared);
    const validation = http.expectOne('/api/simulations/validate');
    expect(validation.request.body.initial_world.agents[0].id).toBe(7);
    validation.flush({ valid: true });
  });

  for (const response of [
    { status: 'needs_clarification' as const, questions: ['Câți agenți?', 'Ce vecinătate?'] },
    { status: 'unsupported' as const, message: 'Acțiunea cerută nu este disponibilă.' },
  ]) {
    it('shows ' + response.status + ' and prevents using the previous example', () => {
      loadExample();
      interpretResponse(response);
      fixture.detectChanges();
      expect(component.automaton()).toBeNull();
      expect(component.description.value).toBe('O lume cu celule și reguli.');
      expect(fixture.nativeElement.textContent).toContain(
        response.status === 'needs_clarification' ? 'Câți agenți?' : response.message,
      );
      component.run();
      component.validate();
      http.expectNone('/api/simulations/prepare');
      component.description.setValue(component.description.value + '\nMai multe detalii.');
      expect(component.interpretation()).toBeNull();
    });
  }

  it.each([502, 503, 504])(
    'preserves the prompt after interpretation HTTP %s and allows retry',
    (status) => {
      component.description.setValue('O descriere care rămâne în formular.');
      component.interpret();
      http
        .expectOne('/api/automata/interpret')
        .flush({ error: 'Serviciul nu răspunde' }, { status, statusText: 'Error' });
      expect(component.error()).toBe('Serviciul nu răspunde');
      expect(component.description.value).toContain('rămâne în formular');
      expect(component.automaton()).toBeNull();
      expect(component.busy()).toBeNull();
      component.interpret();
      http.expectOne('/api/automata/interpret').flush(readyResponse());
      expect(component.readyInterpretation()).not.toBeNull();
    },
  );

  it('invalidates an interpreted and validated definition when the description changes', () => {
    interpretResponse();
    component.validate();
    flushPreparation();
    http.expectOne('/api/simulations/validate').flush({ valid: true });
    expect(component.validated()).toBe(true);
    component.description.setValue('O altă descriere');
    expect(component.interpretation()).toBeNull();
    expect(component.automaton()).toBeNull();
    expect(component.validated()).toBe(false);
    component.run();
    http.expectNone('/api/simulations/prepare');
  });

  it('prevents duplicate actions during interpretation and cancels obsolete input', () => {
    component.description.setValue('Prima descriere');
    component.interpret();
    component.interpret();
    component.loadExample();
    component.run();
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('#description').matches(':disabled')).toBe(true);
    const pending = http.expectOne('/api/automata/interpret');
    http.expectNone('/api/simulations/examples/game-of-life');
    http.expectNone('/api/simulations/prepare');
    component.description.setValue('O descriere nouă');
    expect(pending.cancelled).toBe(true);
    expect(component.busy()).toBeNull();
    expect(component.automaton()).toBeNull();
  });

  it('cancels interpretation on page destruction', () => {
    component.description.setValue('O descriere');
    component.interpret();
    const pending = http.expectOne('/api/automata/interpret');
    fixture.destroy();
    expect(pending.cancelled).toBe(true);
  });

  it('replaces interpretation results when an example is loaded', () => {
    interpretResponse();
    loadExample();
    expect(component.interpretation()).toBeNull();
    expect(component.configuration()).toEqual(request);
    expect(component.dimensions()).toEqual({ rows: 1, columns: 1 });
  });

  it('renders interpretation text as text rather than markup', () => {
    const response = readyResponse();
    response.summary = '<img src=x onerror=alert(1)> descriere';
    interpretResponse(response);
    fixture.detectChanges();
    const summary = fixture.nativeElement.querySelector('#interpretation-summary');
    expect(summary.querySelector('img')).toBeNull();
    expect(summary.textContent).toContain('<img src=x');
  });
});
