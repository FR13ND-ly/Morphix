import { NetworkOption } from '../simulations/simulation.models';

export interface CatalogEntry {
  id: string;
  name: string;
  kind: string;
  origin: 'pretrained' | 'user';
  missing: boolean;
  tag?: string;
  rules?: string;
  parameters?: number;
  comparison?: string;
  verified?: string;
  examples?: string[];
  trained_at?: string;
  description?: string;
}

export interface NetworkMatch {
  network: NetworkOption | null;
  rule: string | null;
  rule_bits: string | null;
  reason: string | null;
  trainable: boolean;
  table: string | null;
  networks: NetworkOption[];
}

export interface TrainingJob {
  id: string;
  status: 'running' | 'done' | 'cancelled' | 'failed';
  phase: 'data' | 'training' | 'verification' | 'done';
  name: string;
  neighborhoods: number;
  simulations?: number;
  pairs?: number;
  epoch?: number;
  epochs?: number;
  correct?: number;
  network?: string;
  exact?: boolean;
  seconds?: number;
  error?: string;
}
