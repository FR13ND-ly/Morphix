import { Component, computed, input, output, signal } from '@angular/core';
import { NetworkGeneration } from '../simulation.models';

const WIDTH = 1096;
const HEIGHT = 270;
const LEFT = 44;
const RIGHT = 1084;
const TOP = 12;
const ZERO = 160;
const DIFF_TOP = 196;
const DIFF_ZERO = 240;

function niceTop(value: number, parts: number) {
  const raw = Math.max(value, 1) / parts;
  const power = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 5, 10].map((factor) => factor * power).find((step) => step >= raw)!;
  return step * parts;
}

function alive(grid: number[][], background: number) {
  return grid.reduce((sum, row) => sum + row.filter((id) => id !== background).length, 0);
}

export function differingCells(count: number) {
  if (count === 1) return '1 celulă diferită';
  return `${count} ${romanianDe(count)}celule diferite`;
}

export function romanianDe(count: number) {
  const tail = count % 100;
  return tail >= 20 || (tail === 0 && count > 0) ? 'de ' : '';
}

@Component({
  selector: 'app-network-chart',
  templateUrl: './network-chart.html',
})
export class NetworkChart {
  readonly generations = input.required<NetworkGeneration[]>();
  readonly current = input.required<number>();
  readonly background = input(0);
  readonly title = input('Celule vii în timp');
  readonly pick = output<number>();

  protected readonly box = { WIDTH, HEIGHT, LEFT, RIGHT, TOP, ZERO, DIFF_TOP, DIFF_ZERO };
  protected readonly hovered = signal<number | null>(null);

  protected readonly chart = computed(() => {
    const frames = this.generations();
    const last = Math.max(frames.length - 1, 1);
    const background = this.background();
    const simulator = frames.map((frame) => alive(frame.simulator, background));
    const network = frames.map((frame) => alive(frame.network, background));
    const differing = frames.map((frame) => frame.mismatched_cells);
    const top = niceTop(Math.max(...simulator, ...network), 4);
    const diffTop = Math.max(10, niceTop(Math.max(...differing), 1));
    const x = (generation: number) => LEFT + (generation * (RIGHT - LEFT)) / last;
    const y = (value: number) => ZERO - (value * (ZERO - TOP)) / top;
    const yDiff = (value: number) => DIFF_ZERO - (value * (DIFF_ZERO - DIFF_TOP)) / diffTop;
    const path = (values: number[], scale: (value: number) => number) =>
      values
        .map(
          (value, index) => `${index ? 'L' : 'M'}${x(index).toFixed(1)} ${scale(value).toFixed(1)}`,
        )
        .join(' ');
    const xStep = niceTop(last / 5, 1);
    const total = differing.reduce((sum, value) => sum + value, 0);
    const steps = frames.length - 1;
    return {
      last,
      columnWidth: (RIGHT - LEFT) / last,
      rows: frames.map((frame, index) => ({
        generation: frame.generation,
        simulator: simulator[index],
        network: network[index],
        differing: differing[index],
      })),
      simulatorPath: path(simulator, y),
      networkPath: path(network, y),
      differingPath: path(differing, yDiff),
      yTicks: [0, 1, 2, 3, 4].map((part) => ({ value: (top * part) / 4, y: y((top * part) / 4) })),
      diffTicks: [0, diffTop].map((value) => ({ value, y: yDiff(value) })),
      xTicks: Array.from({ length: Math.floor(last / xStep) + 1 }, (_, index) => ({
        value: index * xStep,
        x: x(index * xStep),
      })),
      summary:
        steps === 0
          ? 'Doar generația 0, deocamdată'
          : steps === 1
            ? `${differingCells(total)} în generația 1`
            : `${differingCells(total)} în cele ${steps} ${romanianDe(steps)}generații`,
      x,
      y,
      yDiff,
    };
  });

  protected readonly marker = computed(() => {
    const chart = this.chart();
    const row = chart.rows[this.current()];
    return row
      ? { x: chart.x(row.generation), y: chart.y(row.simulator), yDiff: chart.yDiff(row.differing) }
      : null;
  });

  protected readonly tooltip = computed(() => {
    const index = this.hovered();
    const chart = this.chart();
    if (index === null || !chart.rows[index]) return null;
    const x = chart.x(index);
    return {
      row: chart.rows[index],
      x,
      left: (x / WIDTH) * 100 + '%',
      shift:
        index < chart.last * 0.12
          ? 'translateX(0)'
          : index > chart.last * 0.88
            ? 'translateX(-100%)'
            : 'translateX(-50%)',
    };
  });

  protected readonly overlay = computed(() => {
    const half = this.chart().columnWidth / 2;
    return {
      left: ((LEFT - half) / WIDTH) * 100 + '%',
      width: ((RIGHT - LEFT + 2 * half) / WIDTH) * 100 + '%',
      height: (DIFF_ZERO / HEIGHT) * 100 + '%',
    };
  });
}
