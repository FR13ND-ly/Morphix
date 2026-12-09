/** Shape of public/experiments/summary.json, written by experiments/presentation.py. */
export interface DatasetRow {
  file: string;
  title: string;
  use: string;
  size: string;
  examples: number;
  unit: string;
  seed: number | null;
  split: Record<string, number> | null;
  sha256: string;
}

export interface MethodRow {
  method: string;
  accuracy: number;
  f1: number;
  exact: number;
}

export interface GameOfLifeDemo {
  simulation_id: number;
  seed: number;
  density: number;
  rust: string[][];
  nn: string[][];
  wrong_cells: number[];
}

export interface NextStepSection {
  table: MethodRow[];
  best_epoch: number;
  parameters: number;
  training_seconds: number;
  rollout: { size: string; one_step: number; rollout_final: number; exact_final: number }[];
  seeds: number[];
  demos: GameOfLifeDemo[];
  diffusion: {
    kernel: number[][];
    parameters: number;
    best_epoch: number;
    one_step_mae: number;
    rollout_final_mae: number;
    unchanged_final_mae: number;
    mean_final_mae: number;
  };
}

export interface JumpMetrics {
  accuracy: number;
  f1_alive: number;
  exact_grid_accuracy: number;
  changing_cell_accuracy: number;
  grids: number;
}

export interface JumpRow {
  nn: JumpMetrics;
  unchanged: number;
  majority: number;
  parameters: number;
  best_epoch: number;
}

export interface JumpExample {
  input: string[];
  truth: string[];
  prediction: string[];
}

export interface HorizonSection {
  game_of_life: Record<string, JumpRow>;
  rule_30: Record<string, JumpRow>;
  examples: {
    game_of_life: Record<string, JumpExample>;
    rule_30: Record<string, JumpExample>;
  };
  center: {
    bits: number;
    window: number;
    ones_fraction: number;
    test_bits: number;
    train_accuracy: number;
    test_accuracy: number;
    majority_accuracy: number;
    previous_bit_accuracy: number;
    first_bits: string;
  };
}

export type Regime = 'extinct' | 'still' | 'oscillating' | 'unsettled';

export interface QuestionExample {
  world_id: number;
  seed: number;
  density: number;
  initial: string[];
  final: string[];
  truth: {
    regime: Regime;
    count_alive: number;
    repetition_start: number | null;
    period: number | null;
  };
  prediction: {
    regime: Regime;
    probabilities: Record<Regime, number>;
    count_alive: number;
    repetition_start: number;
  };
}

export interface QuestionsSection {
  horizon: number;
  rows: number;
  columns: number;
  worlds: number;
  regime_counts: Record<string, Record<Regime, number>>;
  parameters: number;
  best_epoch: number;
  table: {
    method: string;
    accuracy: number;
    macro_f1: number;
    extinct_accuracy: number;
    settled_accuracy: number;
    count_mae: number;
    settle_mae: number;
  }[];
  confusion: number[][];
  per_class: Record<Regime, { precision: number; recall: number; f1: number; support: number }>;
  by_density: Record<string, number>;
  history: { epoch: number; train_loss: number; validation_loss: number; validation_accuracy: number }[];
  examples: QuestionExample[];
}

export interface ExperimentSummary {
  generated: string;
  datasets: DatasetRow[];
  next_step: NextStepSection;
  horizon?: HorizonSection;
  questions?: QuestionsSection;
}
