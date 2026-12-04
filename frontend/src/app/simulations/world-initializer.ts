import { Injectable } from '@angular/core';
import {
  AgentInitialization,
  CellInitialization,
  Initialization,
  InitialTypeSettings,
  PropertyRange,
  SimulationRequest,
} from './simulation.models';

@Injectable({ providedIn: 'root' })
export class WorldInitializer {
  settings(request: SimulationRequest): InitialTypeSettings[] {
    const cells = request.initial_world.cells.flat();
    const agents = request.initial_world.agents;
    return request.automaton.object_types.map((type) => {
      const typeCells = cells.filter((cell) => cell.type_id === type.id);
      const typeAgents = agents.filter((agent) => agent.state.type_id === type.id);
      const states = [...typeCells, ...typeAgents.map((agent) => agent.state)];
      const terrainTypes = new Set(
        typeAgents.map(
          (agent) => request.initial_world.cells[agent.position.row][agent.position.col].type_id,
        ),
      );
      return {
        type_id: type.id,
        name: type.name,
        cell_weight: Number(((typeCells.length / cells.length) * 100).toFixed(6)),
        agent_count: typeAgents.length,
        agent_cell_type: terrainTypes.size === 1 ? [...terrainTypes][0] : null,
        properties: Object.entries(type.properties).map(([name, definition]) => {
          const values = states.map((state) => state.properties[name]);
          return {
            name,
            definition,
            minimum: values.length ? Math.min(...values) : definition.default_value,
            maximum: values.length ? Math.max(...values) : definition.default_value,
          };
        }),
      };
    });
  }

  plan(settings: InitialTypeSettings[]): Initialization {
    const cells: CellInitialization[] = [];
    const agents: AgentInitialization[] = [];
    let weightSum = 0;
    for (const type of settings) {
      const weight = type.cell_weight;
      const count = type.agent_count;
      if (weight === null || !Number.isFinite(weight) || weight < 0 || weight > 100) {
        throw new Error(`Ponderea pentru „${type.name}” trebuie să fie între 0 și 100.`);
      }
      if (count === null || !Number.isSafeInteger(count) || count < 0) {
        throw new Error(
          `Numărul agenților „${type.name}” trebuie să fie un întreg pozitiv sau zero.`,
        );
      }
      weightSum += weight;
      if (weight === 0 && count === 0) continue;
      const ranges: [string, PropertyRange][] = [];
      for (const property of type.properties) {
        const { minimum, maximum, definition } = property;
        if (
          minimum === null ||
          maximum === null ||
          !Number.isFinite(minimum) ||
          !Number.isFinite(maximum) ||
          minimum > maximum ||
          minimum < definition.min_value ||
          maximum > definition.max_value
        ) {
          throw new Error(
            `Interval invalid pentru „${type.name}.${property.name}”: respectă limitele definite și minim ≤ maxim.`,
          );
        }
        if (
          definition.integer_only &&
          (!Number.isSafeInteger(minimum) ||
            !Number.isSafeInteger(maximum) ||
            !Number.isSafeInteger(maximum - minimum + 1))
        ) {
          throw new Error(
            `„${type.name}.${property.name}” necesită un interval de întregi reprezentabili exact.`,
          );
        }
        ranges.push([property.name, { min: minimum, max: maximum }]);
      }
      const properties = Object.fromEntries(ranges);
      if (weight > 0) cells.push({ type_id: type.type_id, weight, properties });
      if (count > 0) {
        const terrain = type.agent_cell_type;
        if (terrain !== null && !settings.some((candidate) => candidate.type_id === terrain)) {
          throw new Error(`Tipul de teren pentru agenții „${type.name}” nu este definit.`);
        }
        agents.push({ type_id: type.type_id, count, cell_type: terrain, properties });
      }
    }
    if (weightSum <= 0) {
      throw new Error('Cel puțin un tip de celulă trebuie să aibă pondere mai mare decât zero.');
    }
    return { kind: 'random', cells, agents };
  }
}
