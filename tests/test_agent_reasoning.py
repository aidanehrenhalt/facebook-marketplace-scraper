from __future__ import annotations

import unittest

from marketplace_scraper.agent_reasoning import (
    CandidateObservation,
    ReasoningMemory,
    SearchPolicy,
    decide_stop,
    evaluate_candidate,
    record_search_step,
    select_next_search_step,
)
from marketplace_scraper.search_strategy import SearchStep, ShoppingIntent


def ram_intent() -> ShoppingIntent:
    return ShoppingIntent(
        raw_request="32GB DDR5",
        category="ram",
        required_specs={"generation": "ddr5", "capacity_gb": 32},
        target_price_dollars=200,
        maximum_price_dollars=250,
    )


def observation(
    item_id: str,
    query: str,
    title: str,
    *,
    detail: str | None = None,
    price: float | None = 200,
    availability: str | None = None,
) -> CandidateObservation:
    return CandidateObservation(
        listing_id=item_id,
        listing_url=f"https://www.facebook.com/marketplace/item/{item_id}/?ref=search",
        query=query,
        title=title,
        detail_text=detail,
        price_amount=price,
        availability=availability,
        observed_at="2026-08-23T12:00:00+00:00",
    )


class CandidateEvaluationTests(unittest.TestCase):
    def test_missing_ram_specs_need_detail(self) -> None:
        result = evaluate_candidate(
            ram_intent(),
            observation("1", "DDR5 RAM", "Corsair Vengeance RGB kit"),
        )
        self.assertEqual(result.status, "needs_detail")
        self.assertEqual(set(result.missing_specs), {"generation", "capacity_gb"})
        self.assertTrue(result.promising)

    def test_confirmed_ram_requirements_are_confirmed(self) -> None:
        result = evaluate_candidate(
            ram_intent(),
            observation(
                "1",
                "32GB DDR5",
                "Corsair Vengeance 2x16GB DDR5-6000",
                detail="32GB DDR5 desktop memory kit",
            ),
        )
        self.assertEqual(result.status, "confirmed")
        self.assertEqual(result.observed_specs["capacity_gb"], 32)
        self.assertEqual(result.observed_specs["generation"], "ddr5")

    def test_explicit_conflict_system_and_accessory_are_rejected(self) -> None:
        conflict = evaluate_candidate(
            ram_intent(),
            observation("1", "32GB DDR5", "16GB DDR4 memory kit"),
        )
        system = evaluate_candidate(
            ram_intent(),
            observation("2", "32GB DDR5", "Gaming PC with 32GB DDR5 and RTX 4070"),
        )
        accessory = evaluate_candidate(
            ram_intent(),
            observation("3", "32GB DDR5", "Corsair RGB memory light enhancement kit"),
        )
        self.assertEqual(conflict.status, "reject")
        self.assertEqual(set(conflict.conflicting_specs), {"generation", "capacity_gb"})
        self.assertEqual(system.reasons, ("explicit_complete_system",))
        self.assertEqual(accessory.reasons, ("explicit_accessory",))

    def test_component_description_can_mention_gaming_pc_without_becoming_system(self) -> None:
        result = evaluate_candidate(
            ram_intent(),
            observation(
                "1",
                "32GB DDR5",
                "Corsair Vengeance 32GB 2x16GB DDR5 RAM",
                detail="Desktop memory kit, perfect for a gaming PC upgrade.",
            ),
        )

        self.assertEqual(result.status, "confirmed")

    def test_storage_unknown_interface_needs_detail_but_sata_conflicts(self) -> None:
        intent = ShoppingIntent(
            raw_request="1TB NVMe",
            category="storage",
            required_specs={"capacity_gb": 1000, "interface": "nvme"},
        )
        unknown = evaluate_candidate(
            intent,
            observation("1", "1TB NVMe", "Samsung 1TB SSD"),
        )
        conflict = evaluate_candidate(
            intent,
            observation("2", "1TB NVMe", "Samsung 1TB SATA SSD"),
        )
        accessory = evaluate_candidate(
            intent,
            observation("3", "1TB NVMe", "M.2 NVMe enclosure 1TB compatible"),
        )
        self.assertEqual(unknown.status, "needs_detail")
        self.assertIn("interface", unknown.missing_specs)
        self.assertEqual(conflict.status, "reject")
        self.assertIn("interface", conflict.conflicting_specs)
        self.assertEqual(accessory.status, "reject")

    def test_sold_or_pending_candidate_is_rejected(self) -> None:
        sold = evaluate_candidate(
            ram_intent(),
            observation(
                "1",
                "32GB DDR5",
                "32GB DDR5 2x16GB kit",
                availability="sold",
            ),
        )
        self.assertEqual(sold.status, "reject")
        self.assertEqual(sold.reasons, ("listing_sold",))


class ObservationMemoryTests(unittest.TestCase):
    def test_detail_observation_upgrades_candidate_and_preserves_provenance(self) -> None:
        intent = ram_intent()
        first = SearchStep("DDR5 RAM", "broad category discovery", 1)
        second = SearchStep("Corsair Vengeance DDR5", "brand variation", 2)

        update = record_search_step(
            ReasoningMemory(),
            intent,
            first,
            [observation("42", first.query, "Corsair Vengeance RGB kit")],
        )
        self.assertEqual(update.memory.candidates[0].evaluation.status, "needs_detail")

        update = record_search_step(
            update.memory,
            intent,
            second,
            [
                observation(
                    "42",
                    second.query,
                    "Corsair Vengeance RGB kit",
                    detail="32GB (2x16GB) DDR5 6000MHz desktop memory",
                )
            ],
        )
        record = update.memory.candidates[0]
        self.assertEqual(len(update.memory.candidates), 1)
        self.assertEqual(record.evaluation.status, "confirmed")
        self.assertEqual(record.queries, (first.query, second.query))
        self.assertEqual(update.query_yield.marginal_unique_count, 0)
        self.assertEqual(update.query_yield.duplicate_count, 1)
        self.assertEqual(update.query_yield.marginal_promising_count, 0)

    def test_url_only_observation_deduplicates_with_later_explicit_item_id(self) -> None:
        first = SearchStep("DDR5 RAM", "broad", 1)
        second = SearchStep("32GB DDR5", "exact", 2)
        url_only = CandidateObservation(
            query=first.query,
            listing_url="https://www.facebook.com/marketplace/item/42/?ref=search",
            title="Corsair Vengeance RGB kit",
        )
        memory = record_search_step(
            ReasoningMemory(), ram_intent(), first, [url_only]
        ).memory
        memory = record_search_step(
            memory,
            ram_intent(),
            second,
            [observation("42", second.query, "32GB DDR5 2x16GB kit")],
        ).memory
        self.assertEqual(len(memory.candidates), 1)
        self.assertEqual(memory.candidates[0].queries, (first.query, second.query))

    def test_earlier_explicit_conflict_is_not_hidden_by_later_detail(self) -> None:
        first = SearchStep("DDR5 RAM", "broad", 1)
        second = SearchStep("32GB DDR5", "detail", 2)
        memory = record_search_step(
            ReasoningMemory(),
            ram_intent(),
            first,
            [observation("42", first.query, "16GB DDR5 kit")],
        ).memory
        memory = record_search_step(
            memory,
            ram_intent(),
            second,
            [observation("42", second.query, "32GB DDR5 2x16GB kit")],
        ).memory
        self.assertEqual(memory.candidates[0].evaluation.status, "reject")
        self.assertIn("capacity_gb", memory.candidates[0].evaluation.conflicting_specs)

    def test_query_yield_counts_only_globally_new_promising_candidates(self) -> None:
        step = SearchStep("32GB DDR5", "exact specs", 1)
        update = record_search_step(
            ReasoningMemory(),
            ram_intent(),
            step,
            [
                observation("1", step.query, "32GB DDR5 2x16GB kit"),
                observation("2", step.query, "Gaming PC with 32GB DDR5"),
                observation("1", step.query, "32GB DDR5 2x16GB kit"),
            ],
        )
        measured = update.query_yield
        self.assertEqual(measured.total_observations, 3)
        self.assertEqual(measured.marginal_unique_count, 2)
        self.assertEqual(measured.duplicate_count, 1)
        self.assertEqual(measured.marginal_promising_count, 1)
        self.assertEqual(measured.marginal_unique_yield, 0.6667)
        self.assertEqual(measured.marginal_promising_yield, 0.3333)

    def test_memory_round_trips_as_plain_serializable_data(self) -> None:
        step = SearchStep("32GB DDR5", "exact specs", 1)
        memory = record_search_step(
            ReasoningMemory(),
            ram_intent(),
            step,
            [observation("1", step.query, "32GB DDR5 2x16GB kit")],
        ).memory
        restored = ReasoningMemory.from_dict(memory.to_dict())
        self.assertEqual(restored, memory)

    def test_completed_query_cannot_be_recorded_twice(self) -> None:
        step = SearchStep("DDR5 RAM", "broad", 1)
        memory = record_search_step(
            ReasoningMemory(),
            ram_intent(),
            step,
            [observation("1", step.query, "Corsair Vengeance kit")],
        ).memory
        with self.assertRaisesRegex(ValueError, "already been recorded"):
            record_search_step(memory, ram_intent(), step, [])


class AdaptiveSearchTests(unittest.TestCase):
    def test_selection_starts_with_priority_then_diversifies_purpose(self) -> None:
        first = SearchStep("DDR5 RAM", "broad", 1)
        repeated = SearchStep("DDR5 memory", "broad", 2)
        diverse = SearchStep("2x16GB DDR5", "exact layout", 3)
        steps = (first, repeated, diverse)

        initial = select_next_search_step(steps, ReasoningMemory())
        self.assertEqual(initial.step, first)

        memory = record_search_step(
            ReasoningMemory(),
            ram_intent(),
            first,
            [observation("1", first.query, "Gaming PC with DDR5")],
        ).memory
        selected = select_next_search_step(steps, memory)
        self.assertEqual(selected.step, diverse)
        self.assertIn("new_purpose", selected.reasons)

    def test_stop_when_enough_confirmed_candidates_have_prices(self) -> None:
        step = SearchStep("32GB DDR5", "exact specs", 1)
        memory = record_search_step(
            ReasoningMemory(),
            ram_intent(),
            step,
            [
                observation("1", step.query, "32GB DDR5 2x16GB kit", detail="32GB DDR5", price=180),
                observation("2", step.query, "32GB DDR5 2x16GB kit", detail="32GB DDR5", price=200),
                observation("3", step.query, "32GB DDR5 2x16GB kit", detail="32GB DDR5", price=220),
            ],
        ).memory
        decision = decide_stop(memory, (step,))
        self.assertTrue(decision.should_stop)
        self.assertEqual(decision.reason, "enough_confirmed_candidates_and_comps")
        self.assertEqual(decision.confirmed_comps, 3)

    def test_stop_when_recent_queries_have_no_marginal_promising_yield(self) -> None:
        steps = tuple(SearchStep(f"query {index}", f"purpose {index}", index) for index in range(1, 5))
        memory = ReasoningMemory()
        for index, step in enumerate(steps[:3], start=1):
            memory = record_search_step(
                memory,
                ram_intent(),
                step,
                [observation(str(index), step.query, "Gaming PC with 32GB DDR5")],
            ).memory
        decision = decide_stop(
            memory,
            steps,
            SearchPolicy(minimum_steps_before_yield_stop=3, exhausted_yield_window=2),
        )
        self.assertTrue(decision.should_stop)
        self.assertEqual(decision.reason, "marginal_promising_yield_exhausted")


if __name__ == "__main__":
    unittest.main()
