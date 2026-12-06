import json
import unittest

from interpreter import interpret, EXAMPLES


class CompilerTests(unittest.TestCase):
    def ready(self, description):
        result = interpret(description)
        self.assertEqual(result["status"], "ready", result)
        return result

    def clarify(self, description):
        result = interpret(description)
        self.assertEqual(result["status"], "needs_clarification", result)
        self.assertTrue(result["questions"][0])
        self.assertNotIn("automaton", result)

    def test_all_presets_preserve_original_rules(self):
        for text, file in [("Game of Life", "game-of-life"), ("Difuzie", "diffusion"),
                           ("Incendiu de pădure", "forest-fire"), ("Ecosistem cu agenți", "artificial-ecosystem")]:
            result = self.ready(text)
            source = json.loads((EXAMPLES / f"{file}.json").read_text(encoding="utf-8"))
            self.assertEqual(result["automaton"], source["automaton"])

    def test_custom_romanian_automaton_with_boolean_conditions(self):
        result = self.ready("""Nume: viață;
            Tipuri: gol, viu; Vecinătate: Moore; Margini: fixe gol;
            Inițializare: gol 70%, viu 30%;
            Regula: dacă este gol și are exact 3 vecini viu, devine viu;
            Regula: dacă este viu și (vecini(viu) < 2 sau vecini(viu) > 3), devine gol""")
        model = result["automaton"]
        self.assertEqual([t["name"] for t in model["object_types"]], ["gol", "viu"])
        self.assertEqual(model["rules"][0]["condition"]["kind"], "all")
        self.assertEqual(model["rules"][1]["condition"]["args"][1]["kind"], "any")
        self.assertEqual(result["initialization"]["cells"][1]["weight"], 30)
        self.assertEqual(model["boundary"]["state"]["type_id"], 0)

    def test_custom_continuous_diffusion_in_english(self):
        result = self.ready("""Cell types: water;
            Property heat for water: default 10, min 0, max 100, real;
            Neighborhood: von Neumann; Boundary: wrap;
            Initial values: heat between 10 and 80;
            Rule: if always then set heat to (heat + sum_neighbors(heat)) / 5""")
        self.assertEqual(result["automaton"]["rules"][0]["actions"][0]["value"]["kind"], "divide")
        self.assertEqual(result["initialization"]["cells"][0]["properties"], {"heat": {"min": 10, "max": 80}})

    def test_probabilities_are_not_ignored(self):
        result = self.ready("Tipuri: a, b; Regula: dacă este a, devine b cu probabilitate 25%")
        self.assertEqual(result["automaton"]["rules"][0]["probability"], .25)

    def test_dynamic_probability(self):
        result = self.ready("Tipuri: a; Proprietate p pentru a: implicit 0.5, minim 0, maxim 1; Regula: daca mereu, p = p cu probabilitate p")
        self.assertEqual(result["automaton"]["rules"][0]["probability"], {"kind": "property", "args": "p"})

    def test_agents_have_properties_and_movement(self):
        result = self.ready("""Tipuri: iarba; Tipuri de agenți: iepure;
            Proprietate energie pentru iepure: implicit 8, minim 0, maxim 100, întreg;
            Agenți: iepure 2 pe iarba;
            Regula agent: dacă este iepure, scade energie cu 1 și se deplasează aleatoriu într-un vecin liber de tip iarba""")
        rule = result["automaton"]["rules"][0]
        self.assertEqual(rule["target"], "agent")
        self.assertEqual(rule["actions"][1]["selection"], "random")
        self.assertEqual(result["initialization"]["agents"][0]["count"], 2)

    def test_fixed_world_and_explicit_agent_positions(self):
        result = self.ready("Tipuri: a,b; Tipuri de agenti: x; Stare initiala: a b / b a; Agent initial: x la (0,1); Reguli: nicio schimbare")
        world = result["initialization"]["world"]
        self.assertEqual([[c["type_id"] for c in row] for row in world["cells"]], [[0, 1], [1, 0]])
        self.assertEqual(world["agents"][0]["position"], {"row": 0, "col": 1})

    def test_sandpile_uses_generic_numeric_properties(self):
        result = self.ready("Tipuri: nisip; Proprietate grains pentru nisip: implicit 4, minim 0, maxim 1000, intreg; Vecinatate: von Neumann; Regula: daca grains >= 4, scade grains cu 4 si trimite 1 grains fiecarui vecin")
        self.assertEqual(len(result["automaton"]["rules"][0]["actions"]), 5)

    def test_explicit_rules_replace_preset_rules(self):
        result = self.ready("Game of Life; Regula: daca este viu, devine gol")
        self.assertEqual(len(result["automaton"]["rules"]), 1)

    def test_missing_types_rules_unknown_and_conflicting_clauses_need_clarification(self):
        for text in ["un ecosistem realist", "Tipuri: a", "Game of Life; pisicile zboara",
                     "Tipuri: a; Regula: daca este b, devine a", "Tipuri: a, a; Reguli: nicio schimbare",
                     "Tipuri: a; Initializare: a 0; Reguli: nicio schimbare"]:
            with self.subTest(text=text): self.clarify(text)

    def test_unsafe_expressions_are_never_executed(self):
        for expression in ["__import__('os').system('x')", "open('x')", "[1][0]", "True", "a.__class__"]:
            self.clarify(f"Tipuri: a; Proprietate v pentru a: minim 0, maxim 100; Regula: daca mereu, v = {expression}")

    def test_bad_values_and_geometry_are_rejected(self):
        for tail in ["Vecinatate: (0,0)", "Vecinatate: (0,1),(0,1)", "Stare initiala: a a / a",
                     "Regula: daca mereu, devine a cu probabilitate 110%",
                     "Proprietate x pentru a: minim 10, maxim 1", "Margini: magie"]:
            self.clarify("Tipuri: a; Reguli: nicio schimbare; " + tail)

    def test_impossible_agent_terrain_and_bad_position(self):
        self.clarify("Tipuri: a,b; Tipuri de agenti: x; Initializare: a 100; Agenti: x 1 pe b; Reguli: nicio schimbare")
        self.clarify("Tipuri: a; Tipuri de agenti: x; Stare initiala: a; Agent initial: x la (1,0); Reguli: nicio schimbare")

    def test_length_limit(self):
        self.assertEqual(interpret("a" * 20001)["status"], "unsupported")

    def test_explicit_numeric_initial_values(self):
        result = self.ready("Tipuri: apa; Proprietate t pentru apa: minim 0, maxim 100; Stare initiala: apa apa / apa apa; Valoare initiala t la (0,1): 100; Regula: daca mereu, t = t")
        self.assertEqual(result["initialization"]["world"]["cells"][0][1]["properties"]["t"],100)
        self.clarify("Tipuri: a; Stare initiala: a; Initializare: a 100; Reguli: nicio schimbare")

    def test_directional_neighbor_and_negation(self):
        result=self.ready("Tipuri: a,b; Vecinatate: (0,-1),(0,1); Regula: daca vecinul (0,-1) este b si nu este b, devine b")
        condition=result["automaton"]["rules"][0]["condition"]["args"]
        self.assertEqual(condition[0]["args"]["offset"],[0,-1])
        self.assertEqual(condition[1]["kind"],"not")

    def test_agent_changes_terrain_and_can_relocate(self):
        result=self.ready("Tipuri: a,b; Tipuri de agenti: x; Agenti: x 1; Regula agent: daca terrain is a, terenul devine b si se deplaseaza aleatoriu intr-o celula libera")
        self.assertEqual([a["kind"] for a in result["automaton"]["rules"][0]["actions"]],["set_cell_type","move_to_free_cell"])

    def test_invalid_action_combinations_need_clarification(self):
        self.clarify("Tipuri: a; Tipuri de agenti: x; Regula agent: daca mereu, dispare si devine x")
        self.clarify("Tipuri: a; Tipuri de agenti: x; Regula agent: daca mereu, se deplaseaza cu (0,1) si se deplaseaza cu (1,0)")


if __name__ == "__main__":
    unittest.main()
