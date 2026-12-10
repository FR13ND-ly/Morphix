import { AutomatonDefinition } from '../simulations/simulation.models';
import { TrainingJob } from './networks.models';

export const RULE: AutomatonDefinition = {
  name: 'Ciclic',
  object_types: [
    { id: 0, name: 's0', properties: {} },
    { id: 1, name: 's1', properties: {} },
    { id: 2, name: 's2', properties: {} },
  ],
  neighborhood: { offsets: [[0, 1]] },
  boundary: { kind: 'wrap' },
  rules: [],
};

export function job(fields: Partial<TrainingJob> = {}): TrainingJob {
  return {
    id: 'abc',
    status: 'running',
    phase: 'data',
    name: 'Ciclic',
    neighborhoods: 19683,
    simulations: 400,
    ...fields,
  };
}
