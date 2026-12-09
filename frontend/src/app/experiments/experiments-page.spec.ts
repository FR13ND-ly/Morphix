import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { provideRouter, Router } from '@angular/router';
import { vi } from 'vitest';
import { ExperimentSummary } from './experiments.models';
import { ExperimentsPage } from './experiments-page';

function summary(): ExperimentSummary {
  const row = (accuracy: number) => ({
    nn: {
      accuracy,
      f1_alive: accuracy,
      exact_grid_accuracy: accuracy / 2,
      changing_cell_accuracy: accuracy,
      grids: 10,
    },
    unchanged: 0.9,
    majority: 0.5,
    parameters: 100,
    best_epoch: 3,
  });
  const example = { input: ['01', '10'], truth: ['11', '00'], prediction: ['10', '00'] };
  return {
    generated: '2026-12-09',
    datasets: [
      {
        file: 'game-of-life.jsonl',
        title: 'Game of Life 20 × 20',
        use: 'pas următor',
        size: '200 simulări × 50 pași',
        examples: 10000,
        unit: 'tranziții',
        seed: 42,
        split: { train: 140, validation: 30, test: 30 },
        sha256: 'abc',
      },
    ],
    next_step: {
      table: [{ method: 'CNN', accuracy: 1, f1: 1, exact: 1 }],
      best_epoch: 30,
      parameters: 1409,
      training_seconds: 33,
      rollout: [{ size: '20x20', one_step: 1, rollout_final: 1, exact_final: 1 }],
      seeds: [42],
      demos: [
        {
          simulation_id: 8,
          seed: 50,
          density: 0.4,
          rust: [['01', '10'], ['00', '00']],
          nn: [['01', '10'], ['01', '00']],
          wrong_cells: [0, 1],
        },
      ],
      diffusion: {
        kernel: [
          [0, 0.2, 0],
          [0.2, 0.2, 0.2],
          [0, 0.2, 0],
        ],
        parameters: 9,
        best_epoch: 8,
        one_step_mae: 0.000001,
        rollout_final_mae: 0.000002,
        unchanged_final_mae: 18,
        mean_final_mae: 0.8,
      },
    },
    horizon: {
      game_of_life: { '1': row(1), '4': row(0.95) },
      rule_30: { '1': row(1), '8': row(0.6) },
      examples: {
        game_of_life: { '1': example, '4': example },
        rule_30: { '1': { input: ['01'], truth: ['11'], prediction: ['10'] } },
      },
      center: {
        bits: 10001,
        window: 32,
        ones_fraction: 0.5,
        test_bits: 1500,
        train_accuracy: 0.7,
        test_accuracy: 0.5,
        majority_accuracy: 0.49,
        previous_bit_accuracy: 0.5,
        first_bits: '1'.repeat(250),
      },
    },
    questions: {
      horizon: 100,
      rows: 2,
      columns: 2,
      worlds: 10,
      regime_counts: { test: { extinct: 1, still: 1, oscillating: 0, unsettled: 0 } },
      parameters: 1000,
      best_epoch: 5,
      table: [
        {
          method: 'CNN pe grilă',
          accuracy: 0.7,
          macro_f1: 0.6,
          extinct_accuracy: 0.9,
          settled_accuracy: 0.8,
          count_mae: 3,
          settle_mae: 20,
        },
      ],
      confusion: [
        [1, 0, 0, 0],
        [0, 1, 0, 0],
        [0, 0, 0, 0],
        [0, 0, 0, 0],
      ],
      per_class: {
        extinct: { precision: 1, recall: 1, f1: 1, support: 1 },
        still: { precision: 1, recall: 1, f1: 1, support: 1 },
        oscillating: { precision: 0, recall: 0, f1: 0, support: 0 },
        unsettled: { precision: 0, recall: 0, f1: 0, support: 0 },
      },
      by_density: { '0.1': 1 },
      history: [{ epoch: 1, train_loss: 1, validation_loss: 1, validation_accuracy: 0.5 }],
      examples: [
        {
          world_id: 3,
          seed: 50003,
          density: 0.1,
          initial: ['10', '01'],
          final: ['00', '00'],
          truth: { regime: 'extinct', count_alive: 0, repetition_start: 1, period: 1 },
          prediction: {
            regime: 'still',
            probabilities: { extinct: 0.3, still: 0.6, oscillating: 0.05, unsettled: 0.05 },
            count_alive: 1.2,
            repetition_start: 4,
          },
        },
      ],
    },
  };
}

describe('ExperimentsPage', () => {
  let fixture: ComponentFixture<ExperimentsPage>;
  let component: ExperimentsPage;
  let http: HttpTestingController;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [ExperimentsPage],
      providers: [provideHttpClient(), provideHttpClientTesting(), provideRouter([])],
    }).compileComponents();
    fixture = TestBed.createComponent(ExperimentsPage);
    component = fixture.componentInstance;
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => {
    fixture.destroy();
    http.verify();
    vi.restoreAllMocks();
  });

  it('shows the datasets and every experiment tab from the generated summary', () => {
    http.expectOne('/experiments/summary.json').flush(summary());
    fixture.detectChanges();
    const text = () => fixture.nativeElement.textContent as string;
    expect(text()).toContain('game-of-life.jsonl');
    expect(text()).toContain('140 / 30 / 30');
    for (const tab of ['next', 'jump', 'questions', 'rule30'] as const) {
      component.select(tab);
      fixture.detectChanges();
      expect(fixture.nativeElement.querySelector('[role="tabpanel"]').textContent.length).toBeGreaterThan(50);
    }
    expect(text()).toContain('10.001');
    // The jump example falls back to the first k when the chosen one was not run.
    expect(component.jumpK()).toBe('4');
    component.selectedJumpK.set('16');
    expect(component.jumpK()).toBe('1');
    component.select('questions');
    fixture.detectChanges();
    expect(text()).toContain('✗ greșit');
    component.regimeFilter.set('still');
    fixture.detectChanges();
    expect(component.questionExamples()).toEqual([]);
  });

  it('plays the autonomous NN demo and marks wrong cells', () => {
    vi.useFakeTimers();
    try {
      http.expectOne('/experiments/summary.json').flush(summary());
      component.select('next');
      fixture.detectChanges();
      component.toggleDemo();
      vi.advanceTimersByTime(220);
      fixture.detectChanges();
      expect(component.demoStep()).toBe(1);
      expect(fixture.nativeElement.textContent).toContain('NN: 1 celule greșite');
      vi.advanceTimersByTime(220);
      expect(component.demoPlaying()).toBe(false);
    } finally {
      vi.useRealTimers();
    }
  });

  it('opens a test world in the simulator with the Game of Life definition', () => {
    const router = TestBed.inject(Router);
    const navigate = vi.spyOn(router, 'navigate').mockResolvedValue(true);
    http.expectOne('/experiments/summary.json').flush(summary());
    const example = summary().questions!.examples[0];
    component.openInSimulator('world-3', example.initial, example.seed);
    const automaton = {
      name: 'Game of Life',
      object_types: [],
      neighborhood: { offsets: [] },
      boundary: { kind: 'wrap' },
      rules: [],
    };
    http.expectOne('/api/simulations/examples/game-of-life').flush({
      automaton,
      initial_world: { cells: [[{ type_id: 0, properties: {} }]], agents: [] },
      generations: 2,
      seed: 42,
    });
    const run = http.expectOne('/api/simulations/run');
    expect(run.request.body.seed).toBe(50003);
    expect(run.request.body.generations).toBe(0);
    expect(run.request.body.initial_world.cells.map((row: { type_id: number }[]) => row.map((c) => c.type_id))).toEqual([
      [1, 0],
      [0, 1],
    ]);
    run.flush({ id: 12, seed: 50003, history: [] });
    expect(navigate).toHaveBeenCalledWith(['/simulations', 12]);
  });

  it('explains how to produce the results when the summary is missing', () => {
    http.expectOne('/experiments/summary.json').flush('', { status: 404, statusText: 'Not Found' });
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('presentation.py');
  });
});
