use std::collections::HashSet;

use backend::{
    models::{
        automaton::AutomatonDefinition, interpretation::Initialization,
        simulation::SimulationRequest, world::World,
    },
    simulator,
    world_initializer::generate,
};
use serde_json::{Value, json};

fn automaton() -> AutomatonDefinition {
    serde_json::from_value(json!({
        "name": "Generated world",
        "object_types": [
            {"id": 0, "name": "empty", "properties": {}},
            {"id": 1, "name": "terrain", "properties": {
                "heat": {"default_value": 20, "min_value": -100, "max_value": 100, "integer_only": false},
                "moisture": {"default_value": 0.5, "min_value": 0, "max_value": 1, "integer_only": false}
            }},
            {"id": 2, "name": "walker", "properties": {
                "energy": {"default_value": 8, "min_value": 0, "max_value": 100, "integer_only": true},
                "age": {"default_value": 0, "min_value": 0, "max_value": 100, "integer_only": true}
            }},
            {"id": 3, "name": "other", "properties": {}}
        ],
        "neighborhood": {"offsets": [[-1, 0], [1, 0], [0, -1], [0, 1]]},
        "boundary": {"kind": "wrap"},
        "rules": []
    }))
    .unwrap()
}

fn random_value() -> Value {
    json!({
        "kind": "random",
        "cells": [
            {"type_id": 0, "weight": 3},
            {"type_id": 1, "weight": 7, "properties": {"heat": {"min": 10, "max": 20}}}
        ],
        "agents": [
            {"type_id": 2, "count": 12, "cell_type": 1, "properties": {"energy": {"min": 4, "max": 12}}},
            {"type_id": 3, "count": 8}
        ]
    })
}

fn plan(value: Value) -> Initialization {
    serde_json::from_value(value).unwrap()
}

fn snapshot(world: &World) -> Value {
    serde_json::to_value(world).unwrap()
}

#[test]
fn generation_repeats_with_the_same_seed_without_changing_the_plan() {
    let definition = automaton();
    let initialization = plan(random_value());
    let before = serde_json::to_value(&initialization).unwrap();
    let first = generate(&definition, &initialization, 8, 9, 42).unwrap();
    let second = generate(&definition, &initialization, 8, 9, 42).unwrap();
    assert_eq!(snapshot(&first), snapshot(&second));
    assert_eq!(serde_json::to_value(&initialization).unwrap(), before);
}

#[test]
fn different_seeds_including_the_high_bits_change_the_world() {
    let definition = automaton();
    let initialization = plan(random_value());
    let first = generate(&definition, &initialization, 8, 9, 42).unwrap();
    for seed in [43, (1u64 << 40) | 42, u64::MAX] {
        let next = generate(&definition, &initialization, 8, 9, seed).unwrap();
        assert_ne!(snapshot(&first), snapshot(&next), "seed {seed}");
    }
}

#[test]
fn generated_states_obey_ranges_defaults_terrain_and_unique_positions() {
    let definition = automaton();
    let world = generate(&definition, &plan(random_value()), 8, 9, 42).unwrap();
    assert_eq!((world.height(), world.width()), (8, 9));
    definition.validate_world(&world).unwrap();
    for state in world.cells.iter().flatten() {
        match state.type_id {
            0 => assert!(state.properties.is_empty()),
            1 => {
                assert!((10.0..=20.0).contains(&state.properties["heat"]));
                assert_eq!(state.properties["moisture"], 0.5);
            }
            other => panic!("Unexpected cell type {other}"),
        }
    }
    assert_eq!(world.agents.len(), 20);
    assert_eq!(
        world
            .agents
            .iter()
            .filter(|agent| agent.state.type_id == 2)
            .count(),
        12
    );
    assert_eq!(
        world
            .agents
            .iter()
            .filter(|agent| agent.state.type_id == 3)
            .count(),
        8
    );
    let mut positions = HashSet::new();
    for (index, agent) in world.agents.iter().enumerate() {
        assert_eq!(agent.id, index as u64 + 1);
        assert!(positions.insert(agent.position));
        assert!(agent.position.row < 8 && agent.position.col < 9);
        if agent.state.type_id == 2 {
            assert_eq!(
                world.cells[agent.position.row][agent.position.col].type_id,
                1
            );
            let energy = agent.state.properties["energy"];
            assert!((4.0..=12.0).contains(&energy));
            assert_eq!(energy.fract(), 0.0);
            assert_eq!(agent.state.properties["age"], 0.0);
        }
    }
}

#[test]
fn relative_weights_affect_the_distribution_without_fixing_exact_cell_counts() {
    let mut value = random_value();
    value["agents"] = json!([]);
    let world = generate(&automaton(), &plan(value), 100, 100, 42).unwrap();
    let terrain_count = world
        .cells
        .iter()
        .flatten()
        .filter(|cell| cell.type_id == 1)
        .count();
    assert!(
        (6_500..=7_500).contains(&terrain_count),
        "terrain count {terrain_count}"
    );
}

#[test]
fn zero_weight_groups_are_never_selected_and_do_not_consume_random_values() {
    let mut value = random_value();
    value["cells"][0]["weight"] = json!(0);
    let first = generate(&automaton(), &plan(value.clone()), 8, 9, 42).unwrap();
    value["cells"].as_array_mut().unwrap().push(json!({
        "type_id": 2, "weight": 0, "properties": {"energy": {"min": 0, "max": 100}}
    }));
    let second = generate(&automaton(), &plan(value), 8, 9, 42).unwrap();
    assert_eq!(snapshot(&first), snapshot(&second));
    assert!(second.cells.iter().flatten().all(|cell| cell.type_id == 1));
}

#[test]
fn samples_integer_endpoints_and_continuous_values() {
    let initialization = plan(json!({
        "kind": "random",
        "cells": [{"type_id": 1, "weight": 1, "properties": {"heat": {"min": -3.25, "max": 7.5}}}],
        "agents": [{"type_id": 2, "count": 128, "properties": {"energy": {"min": 0, "max": 2}}}]
    }));
    let world = generate(&automaton(), &initialization, 32, 32, 42).unwrap();
    let energies: HashSet<_> = world
        .agents
        .iter()
        .map(|agent| agent.state.properties["energy"] as i32)
        .collect();
    assert_eq!(energies, HashSet::from([0, 1, 2]));
    let heat: Vec<_> = world
        .cells
        .iter()
        .flatten()
        .map(|cell| cell.properties["heat"])
        .collect();
    assert!(
        heat.iter()
            .all(|value| value.is_finite() && (-3.25..=7.5).contains(value))
    );
    assert!(heat.iter().any(|value| *value < 0.0));
    assert!(
        heat.iter()
            .any(|value| *value > 0.0 && value.fract() != 0.0)
    );
}

#[test]
fn equal_range_endpoints_and_omitted_properties_keep_exact_values() {
    let initialization = plan(json!({
        "kind": "random",
        "cells": [{"type_id": 1, "weight": 1, "properties": {"heat": {"min": 15.5, "max": 15.5}}}],
        "agents": [{"type_id": 2, "count": 8, "properties": {"energy": {"min": 8, "max": 8}}}]
    }));
    let world = generate(&automaton(), &initialization, 1, 20, 42).unwrap();
    for cell in &world.cells[0] {
        assert_eq!(cell.properties["heat"], 15.5);
        assert_eq!(cell.properties["moisture"], 0.5);
    }
    for agent in &world.agents {
        assert_eq!(agent.state.properties["energy"], 8.0);
        assert_eq!(agent.state.properties["age"], 0.0);
    }
}

#[test]
fn constrained_agents_get_scarce_terrain_even_when_listed_after_unrestricted_agents() {
    let definition = automaton();
    let mut value = json!({
        "kind": "random",
        "cells": [{"type_id": 0, "weight": 1}, {"type_id": 1, "weight": 1}],
        "agents": []
    });
    let terrain_plan = plan(value.clone());
    value["agents"] = json!([
        {"type_id": 3, "count": 1},
        {"type_id": 2, "count": 1, "cell_type": 1}
    ]);
    let agent_plan = plan(value);
    let mut checked = 0;
    for seed in 0..50 {
        let terrain = generate(&definition, &terrain_plan, 1, 2, seed).unwrap();
        if terrain.cells[0]
            .iter()
            .filter(|cell| cell.type_id == 1)
            .count()
            != 1
        {
            continue;
        }
        let world = generate(&definition, &agent_plan, 1, 2, seed).unwrap();
        for agent in &world.agents {
            let terrain = world.cells[0][agent.position.col].type_id;
            assert_eq!(terrain, if agent.state.type_id == 2 { 1 } else { 0 });
        }
        assert_eq!(world.agents.len(), 2);
        assert_ne!(world.agents[0].position, world.agents[1].position);
        checked += 1;
    }
    assert!(checked > 0);
}

#[test]
fn multiple_agent_groups_share_terrain_without_reusing_positions() {
    let initialization = plan(json!({
        "kind": "random", "cells": [{"type_id": 1, "weight": 1}],
        "agents": [
            {"type_id": 3, "count": 1},
            {"type_id": 2, "count": 2, "cell_type": 1, "properties": {"energy": {"min": 3, "max": 3}}},
            {"type_id": 2, "count": 3, "cell_type": 1, "properties": {"energy": {"min": 9, "max": 9}}}
        ]
    }));
    let world = generate(&automaton(), &initialization, 2, 3, 42).unwrap();
    let positions: HashSet<_> = world.agents.iter().map(|agent| agent.position).collect();
    assert_eq!(positions.len(), 6);
    assert_eq!(
        world
            .agents
            .iter()
            .filter(|agent| agent.state.properties.get("energy") == Some(&3.0))
            .count(),
        2
    );
    assert_eq!(
        world
            .agents
            .iter()
            .filter(|agent| agent.state.properties.get("energy") == Some(&9.0))
            .count(),
        3
    );
}

#[test]
fn missing_generated_terrain_reports_the_requested_and_available_positions() {
    let mut value = json!({
        "kind": "random",
        "cells": [{"type_id": 0, "weight": 1}, {"type_id": 1, "weight": f64::MIN_POSITIVE}],
        "agents": [{"type_id": 2, "count": 1, "cell_type": 1}]
    });
    let initialization = plan(value.clone());
    let first = generate(&automaton(), &initialization, 2, 2, 42).unwrap_err();
    let second = generate(&automaton(), &initialization, 2, 2, 42).unwrap_err();
    assert_eq!(first, second);
    assert!(
        first.contains("Agent group 0: Requested 1 agents of type 2"),
        "{first}"
    );
    assert!(first.contains("only 0 permitted positions"), "{first}");
    value["agents"][0]["count"] = json!(0);
    assert!(
        generate(&automaton(), &plan(value), 2, 2, 42)
            .unwrap()
            .agents
            .is_empty()
    );
}

#[test]
fn validates_dimensions_capacity_and_references_before_allocating_the_grid() {
    let definition = automaton();
    let initialization = plan(random_value());
    for (rows, columns) in [
        (0, 2),
        (2, 0),
        (usize::MAX, 2),
        (1, 1),
        (1_000_000, 1_000_000),
    ] {
        assert!(generate(&definition, &initialization, rows, columns, 42).is_err());
    }
    let mut unknown = random_value();
    unknown["cells"][0]["type_id"] = json!(255);
    assert!(generate(&definition, &plan(unknown), 8, 9, 42).is_err());
    let mut invalid_range = random_value();
    invalid_range["agents"][0]["properties"]["energy"] = json!({"min": 20, "max": 10});
    assert!(generate(&definition, &plan(invalid_range), 8, 9, 42).is_err());
}

#[test]
fn fixed_worlds_preserve_states_and_agent_ids_and_are_independent_clones() {
    for source in [
        include_str!("../examples/game-of-life.json"),
        include_str!("../examples/forest-fire.json"),
        include_str!("../examples/diffusion.json"),
        include_str!("../examples/artificial-ecosystem.json"),
    ] {
        let request: SimulationRequest = serde_json::from_str(source).unwrap();
        let rows = request.initial_world.height();
        let columns = request.initial_world.width();
        let expected = snapshot(&request.initial_world);
        let initialization = Initialization::Fixed {
            world: request.initial_world,
        };
        for seed in [0, 42, u64::MAX] {
            let mut world =
                generate(&request.automaton, &initialization, rows, columns, seed).unwrap();
            assert_eq!(snapshot(&world), expected);
            world.cells[0].clear();
            let Initialization::Fixed { world } = &initialization else {
                unreachable!();
            };
            assert_eq!(snapshot(world), expected);
        }
        assert!(generate(&request.automaton, &initialization, rows + 1, columns, 42).is_err());
    }
}

#[test]
fn wide_numeric_ranges_produce_finite_values_without_overflow() {
    for integer_only in [false, true] {
        for (min, max) in [
            (-f64::MAX, f64::MAX),
            (f64::MAX / 2.0, f64::MAX),
            (-f64::MAX, -f64::MAX / 2.0),
            (f64::MAX, f64::MAX),
        ] {
            let mut definition = automaton();
            let heat = definition.object_types[1]
                .properties
                .get_mut("heat")
                .unwrap();
            heat.min_value = min;
            heat.max_value = max;
            heat.default_value = min;
            heat.integer_only = integer_only;
            let initialization = plan(json!({
                "kind": "random", "agents": [],
                "cells": [{"type_id": 1, "weight": 1, "properties": {"heat": {"min": min, "max": max}}}]
            }));
            let world = generate(&definition, &initialization, 1, 64, 42).unwrap();
            for cell in &world.cells[0] {
                let value = cell.properties["heat"];
                assert!(value.is_finite() && (min..=max).contains(&value));
                if integer_only {
                    assert_eq!(value.fract(), 0.0);
                }
            }
        }
    }
}

#[test]
fn generated_ecosystem_runs_and_replays_through_the_existing_simulator() {
    let request: SimulationRequest =
        serde_json::from_str(include_str!("../examples/artificial-ecosystem.json")).unwrap();
    let initialization = plan(json!({
        "kind": "random",
        "cells": [{"type_id": 0, "weight": 3}, {"type_id": 1, "weight": 7}],
        "agents": [
            {"type_id": 2, "count": 10, "properties": {"energy": {"min": 8, "max": 12}}},
            {"type_id": 3, "count": 3, "properties": {"energy": {"min": 12, "max": 18}}}
        ]
    }));
    let initial = generate(&request.automaton, &initialization, 20, 20, 42).unwrap();
    let first = simulator::run(&request.automaton, &initial, 5, 42, true).unwrap();
    let repeated = generate(&request.automaton, &initialization, 20, 20, 42).unwrap();
    let second = simulator::run(&request.automaton, &repeated, 5, 42, true).unwrap();
    assert_eq!(first.len(), 6);
    assert_eq!(first[0].world.agents.len(), 13);
    assert_eq!(
        serde_json::to_value(&first).unwrap(),
        serde_json::to_value(&second).unwrap()
    );
    assert_ne!(snapshot(&first[0].world), snapshot(&first[5].world));
}
