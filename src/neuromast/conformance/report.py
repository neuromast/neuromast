"""Report checks, registry groups and the device rules each run can account for."""

import json
from dataclasses import asdict, dataclass, field
from typing import Literal

from neuromast.data import read_json

Grade = Literal["simulated", "bench-measured", "witnessed"]
Verdict = Literal["pass", "fail", "skip"]


@dataclass(frozen=True)
class RuleChecks:
    vectors: tuple[str, ...] = ()
    tests: tuple[str, ...] = ()
    gap: str = ""
    route_checks: tuple[str, ...] = ()

    @property
    def checks(self) -> tuple[str, ...]:
        return self.vectors + self.route_checks


# A mapped check can exercise part of a rule. The gap records outstanding evidence.
RULE_CHECKS = {
    "DC-1": RuleChecks(
        tests=(
            "tests/gateway/test_installation.py::test_two_refs_naming_one_output_must_resolve_to_one_enforcer",
            "tests/gateway/test_installation.py::test_aliases_of_one_output_are_one_budget_in_the_authority",
        ),
        gap="One authority is checked within one service; two services are not compared.",
    ),
    "DC-2": RuleChecks(
        vectors=("serial/stop", "serial/reboot", "serial/hold"),
        tests=(
            "tests/test_node.py::test_stop_ends_a_hold_and_a_pulse",
            "tests/firmware/test_usb.py::test_boot_probes_over_binary_usb_and_refreshes_watchdog",
            "tests/firmware/test_boards.py::test_board_clock_expires_relay_without_gateway_input",
        ),
        gap="Brown-out needs bench evidence.",
    ),
    "DC-3": RuleChecks(
        vectors=("serial/drops", "serial/handover"),
        tests=(
            "tests/test_node.py::test_lines_a_node_drops",
            "tests/gateway/test_driver_host.py::test_a_reply_whose_tag_fails_is_dropped_as_lost",
            "tests/gateway/test_driver_host.py::test_a_replayed_frame_is_dropped",
        ),
        gap="TCP and MQTT have no binding checks here.",
    ),
    "DC-4": RuleChecks(
        vectors=("serial/write",),
        tests=(
            "tests/gateway/test_authority.py::test_an_admission_signed_after_its_checks_lets_the_write_through",
            "tests/gateway/test_authority.py::test_a_forged_request_under_a_valid_link_tag_is_refused_by_the_node",
            "tests/test_node.py::test_a_full_table_of_running_commands",
        ),
        gap="The full check order needs additional negative controls.",
    ),
    "DC-5": RuleChecks(
        vectors=("serial/write", "serial/hold", "serial/boundary", "serial/level"),
        tests=(
            "tests/firmware/test_boards.py::test_pulse_budget_and_maximum_on_time_are_enforced",
        ),
        gap="Limit immutability is unchecked.",
    ),
    "DC-6": RuleChecks(
        vectors=("serial/write",),
        tests=(
            "tests/test_node.py::test_retries_and_dry_runs_of_a_recorded_cmd",
            "tests/adapters/test_runtime.py::test_restart_resolves_start_outside_command_table",
        ),
        gap="An independent effect count on hardware is unchecked.",
    ),
    "DC-7": RuleChecks(
        vectors=("serial/preview", "serial/write"),
        tests=(
            "tests/gateway/test_executor.py::test_a_dry_run_reaches_the_device_and_claims_nothing",
        ),
        gap="The absence of an effect needs a direct output state check.",
    ),
    "DC-8": RuleChecks(
        vectors=("serial/stop", "serial/recovery"),
        tests=(
            "tests/test_node.py::test_stop_ends_a_hold_and_a_pulse",
            "tests/firmware/test_boards.py::test_series_stop_latches_until_local_reset",
        ),
        gap="Node pre-emption of queued work is unchecked.",
    ),
    "DC-9": RuleChecks(
        vectors=("serial/hold", "serial/interlock"),
        tests=(
            "tests/test_node.py::test_an_open_interlock_ends_a_hold",
            "tests/firmware/test_boards.py::test_board_clock_expires_relay_without_gateway_input",
        ),
        gap="The fault-induced end needs a fault case.",
    ),
    "DC-10": RuleChecks(
        vectors=("serial/reboot", "serial/recovery", "serial/wrap"),
        tests=(
            "tests/test_node.py::test_inhibited_until_one_period_after_boot",
            "tests/test_sim.py::test_starting_at_the_maximum_tick_does_not_restore_boot_inhibit",
        ),
    ),
    "DC-11": RuleChecks(
        vectors=("serial/evict", "serial/reboot"),
        tests=("tests/test_node.py::test_a_full_table_of_running_commands",),
        gap="Stop with a full table of running commands is unchecked.",
    ),
    "DC-12": RuleChecks(
        vectors=("serial/drops",),
        tests=(
            "tests/test_node.py::test_a_split_line_and_a_slow_line",
            "tests/test_node.py::test_an_over_long_line_in_pieces",
        ),
        gap="A partial line during an active lease needs a timing check.",
    ),
    "DC-13": RuleChecks(
        vectors=("serial/refusals", "stdio/refusals"),
        tests=(
            "tests/gateway/test_executor.py::test_an_overlong_pulse_is_refused_with_its_bound_and_the_dry_run_shows_it",
            "tests/gateway/test_executor.py::test_the_devices_own_refusal_reaches_the_agent_unchanged",
        ),
    ),
    "DC-14": RuleChecks(
        vectors=("serial/hold",),
        tests=(
            "tests/adapters/test_runtime.py::test_admission_scope_and_wrap",
            "tests/firmware/test_boards.py::test_board_clock_expires_relay_without_gateway_input",
        ),
        gap="The installed loss bound needs a check against the limits sheet.",
    ),
    "DC-15": RuleChecks(
        vectors=("serial/write", "serial/wrap"),
        tests=(
            "tests/firmware/test_usb.py::test_firmware_replays_every_serial_vector",
            "tests/test_node_rules.py::test_a_pulse_and_its_settling_must_fit_the_admission",
            "tests/test_node_rules.py::test_settling_shortens_the_longest_pulse",
            "tests/test_node_rules.py::test_a_hold_admission_shorter_than_settling_is_refused",
        ),
        gap="The vector outputs settle in 0 ms, so settling is checked by pytest only.",
    ),
    "DC-16": RuleChecks(
        vectors=("stdio/nm-sim-spectro",),
        tests=(
            "tests/adapters/test_p1s.py::test_light_deadline_stop_and_native_refusal",
            "tests/adapters/test_vectors.py::test_wire[nm-sim-spectro]",
        ),
        gap="The native deadline is simulated. Cut tests need a bench.",
    ),
    "DC-17": RuleChecks(
        tests=(
            "tests/gateway/test_installation.py::test_a_changed_load_voids_its_site_block_until_the_owner_reapproves",
        ),
        gap="The owner records a load change; nothing detects an unrecorded one.",
    ),
    "DC-18": RuleChecks(
        vectors=("serial/pair", "serial/drops", "serial/wipe"),
        tests=(
            "tests/test_node.py::test_pairing_window",
            "tests/firmware/test_boards.py::test_button_pairs_wipes_and_requires_a_fresh_press",
            "tests/firmware/test_usb.py::test_power_on_hold_wipes_only_after_startup_plus_wipe_hold[startup-plus-wipe-hold-wipes]",
            "tests/firmware_esp32/test_esp32_firmware.py::test_wipe_needs_a_fresh_hold_after_the_startup_window[held-from-power-on-is-ignored]",
            "tests/firmware_esp32/test_esp32_firmware.py::test_wipe_needs_a_fresh_hold_after_the_startup_window[hold-after-startup]",
        ),
        gap="Shipped credentials need a release check.",
    ),
    "DC-19": RuleChecks(
        vectors=("stdio/nm-sim-p1s",),
        tests=(
            "tests/adapters/test_p1s.py::test_qualified_pause_needs_gate_and_later_native_status",
            "tests/adapters/test_p1s.py::test_no_passthrough_even_with_config_permission[gcode_line]",
            "tests/adapters/test_p1s.py::test_no_passthrough_even_with_config_permission[upgrade]",
            "tests/adapters/test_p1s.py::test_light_deadline_stop_and_native_refusal",
        ),
        gap="The allow-list needs independent vendor-interface evidence.",
    ),
    "DC-20": RuleChecks(
        vectors=("stdio/nm-sim-p1s", "stdio/nm-sim-spectro"),
        tests=(
            "tests/adapters/test_runtime.py::test_lost_reply_and_fence",
            "tests/adapters/test_runtime.py::test_console_settlement_is_separate_from_release[False]",
            "tests/adapters/test_runtime.py::test_console_settlement_is_separate_from_release[True]",
        ),
        gap="Owner console decisions and spending after ambiguity need an end-to-end check.",
    ),
    "DC-21": RuleChecks(
        tests=(
            "tests/gateway/test_installation.py::test_a_write_capable_driver_needs_a_fresh_index_or_an_owner_override",
            "tests/gateway/test_installation.py::test_an_enabled_driver_keeps_reading_on_a_stale_index_but_a_new_one_waits",
        ),
        gap="The override is a local owner command, not yet a console page; no index is signed.",
    ),
    "DC-22": RuleChecks(
        vectors=("serial/write", "serial/level", "serial/reboot"),
        tests=("tests/test_serial_vectors.py::test_every_line",),
        gap="Some first-failure combinations are unchecked.",
    ),
    "DC-23": RuleChecks(
        vectors=("serial/handover",),
        tests=(
            "tests/test_node.py::test_hello_is_checked_and_pending",
            "tests/test_node_rules.py::test_a_pending_hello_keeps_the_session_and_its_admissions",
        ),
        gap="No vector writes under an admission taken before a pending hello; pytest checks it.",
    ),
    "DC-24": RuleChecks(
        vectors=("serial/handover", "authority-nm05/7", "authority-nm05/8", "authority-nm05/9"),
        tests=(
            "tests/test_authority_vectors.py::test_a_forged_challenge_shows_nothing",
            "tests/gateway/test_authority.py::test_revocation_stays_pending_until_an_outstanding_lease_is_dead",
            "tests/gateway/test_authority.py::test_a_proven_replacement_can_complete_revocation_without_signing",
        ),
        gap="Dispatch to a successor after handover needs its own check.",
    ),
    "DC-25": RuleChecks(
        vectors=("serial/unknown", "stdio/nm-sim-tray"),
        tests=(
            "tests/firmware/test_boards.py::test_picobricks_reports_live_readings_and_gaps",
            "tests/firmware/test_usb.py::test_periodic_report_uses_the_confirmed_session",
            "tests/adapters/test_camera.py::test_mask_coverage_capture_and_expiry",
        ),
        route_checks=("route/read",),
    ),
    "DC-26": RuleChecks(
        vectors=(
            "serial/crash",
            "serial/recovery",
            "authority-nm05/1",
            "authority-nm05/2",
            "authority-nm05/3",
            "authority-nm05/4",
            "authority-nm05/5",
            "authority-nm05/6",
        ),
        tests=(
            "tests/gateway/test_executor.py::test_a_lost_reply_is_settled_by_reading_the_cmd_and_never_resent",
            "tests/gateway/test_executor.py::test_a_reply_lost_for_good_is_unknown_and_its_retry_starts_nothing",
            "tests/gateway/test_executor.py::test_a_restart_while_dispatching_settles_the_command_by_reading_it",
            "tests/gateway/test_executor.py::test_an_unknown_pulse_fences_its_output_until_settled_but_never_a_stop",
            "tests/gateway/test_holds.py::test_hold_needs_a_local_gesture_and_lost_renew_reply_is_settled_from_health",
        ),
        gap="The gateway journal and lost renewal handling need pytest beyond the vector replay.",
    ),
    "DC-27": RuleChecks(
        tests=(
            "tests/gateway/test_authority.py::test_pairing_keeps_s_in_the_service_after_the_nodes_proof",
            "tests/gateway/test_authority.py::test_the_authority_interface_hands_over_the_link_key_and_never_the_secret",
        ),
        gap="Exclusive ownership of the real serial port and absence from logs need site evidence.",
    ),
    "DC-28": RuleChecks(
        vectors=("serial/reboot", "serial/wipe"),
        tests=(
            "tests/firmware/test_boards.py::test_series_stop_latches_until_local_reset",
            "tests/adapters/test_runtime.py::test_stop_latch_survives_a_fresh_launcher_config",
        ),
        gap="Latch persistence has simulated evidence only.",
    ),
    "DC-29": RuleChecks(
        tests=(
            "tests/gateway/test_authority.py::test_the_service_runs_as_its_own_process",
            "tests/gateway/test_authority.py::test_the_socket_server_refuses_the_wrong_gateway_uid",
            "tests/gateway/test_authority.py::test_output_adapter_cannot_use_an_agent_uid",
            "tests/gateway/test_console.py::test_plain_loopback_cannot_read_console_records",
            "tests/gateway/test_driver_host.py::"
            "test_packaged_adapter_journal_recovers_with_a_read_only_config_directory",
            "tests/gateway/test_driver_host.py::test_packaged_adapter_recovers_across_real_sudo_launches",
            "tests/test_serve_sim.py::test_agent_pulses_need_an_isolated_authority[asyncio]",
            "tests/test_serve_sim.py::"
            "test_isolated_simulator_pulse_validates_and_agent_cannot_reach_owner[asyncio]",
        ),
        route_checks=("route/DC-29",),
        gap="Simulation covers the process and socket. Full isolation needs deployed OS evidence.",
    ),
    "DC-30": RuleChecks(
        vectors=(
            "authority-nm05/10",
            "authority-nm05/11",
            "authority-nm05/12",
            "authority-nm05/13",
        ),
        tests=(
            "tests/gateway/test_authority.py::test_an_exchange_slower_than_a_second_is_not_signed",
            "tests/gateway/test_authority.py::test_a_wall_clock_step_cannot_hide_a_slow_exchange",
            "tests/gateway/test_authority.py::test_a_proof_altered_by_the_driver_host_is_not_signed",
            "tests/test_authority_vectors.py::test_case[an admission across the tick wrap]",
        ),
        gap="The vector replay checks deadline conversion. Signing and proof checks need pytest.",
    ),
    "DC-31": RuleChecks(
        vectors=("stdio/nm-sim-spectro",),
        tests=(
            "tests/adapters/test_runtime.py::test_restart_resolves_start_outside_command_table",
        ),
        gap="Record retention through result expiry is unchecked.",
    ),
}


def rule_coverage() -> dict[str, int]:
    """Count rules with mapped evidence, independent of a run's outcomes."""
    return {
        "checked_by_vector": sum(bool(rule.vectors) for rule in RULE_CHECKS.values()),
        "checked_by_test": sum(bool(rule.tests) for rule in RULE_CHECKS.values()),
        "unchecked": sum(not (rule.checks or rule.tests) for rule in RULE_CHECKS.values()),
    }


def rule_map_lines() -> list[str]:
    """Format the device rule map for the terminal."""
    lines = ["Device rule map (pytest tests listed for reference)"]
    for id, rule in RULE_CHECKS.items():
        lines.append(id)
        for label, ids in (
            ("Vector", rule.vectors),
            ("Route", rule.route_checks),
            ("Pytest", rule.tests),
        ):
            lines.extend(f"  {label}  {identifier}" for identifier in ids)
        if rule.gap:
            lines.append(f"  {rule.gap}")
    counts = rule_coverage()
    lines.append(
        f"Checked by vector {counts['checked_by_vector']} | "
        f"Checked by test {counts['checked_by_test']} | Unchecked {counts['unchecked']}"
    )
    return lines


@dataclass(frozen=True)
class Check:
    id: str
    group: str
    verdict: Verdict
    evidence_grade: Grade
    detail: str


@dataclass
class Report:
    target: str
    grade: Grade
    evidence_reference: str | None = None
    checks: list[Check] = field(default_factory=list[Check])

    def add(
        self, id: str, group: str, verdict: Verdict, detail: str, grade: Grade | None = None
    ) -> None:
        """Record one verdict with the grade of its own evidence."""
        self.checks.append(Check(id, group, verdict, grade or self.grade, detail))

    def groups(self) -> list[tuple[str, int, int, int]]:
        """Count the checks for each registry group, including empty groups."""
        registry = read_json("registry/rules.json")
        rows: list[tuple[str, int, int, int]] = []
        for group in registry["groups"]:
            checks = [c.verdict for c in self.checks if c.group == group]
            rows.append(
                (
                    group,
                    checks.count("pass"),
                    checks.count("fail"),
                    checks.count("skip") or int(not checks),
                )
            )
        return rows

    def json(self) -> str:
        """Serialize the evidence record and a verdict for every device rule."""
        registry = read_json("registry/rules.json")
        by_id = {check.id: check for check in self.checks}
        rules: list[dict[str, object]] = []
        for rule in registry["rules"]:
            id: str = rule["id"]
            if not id.startswith("DC-"):
                continue
            mapping = RULE_CHECKS[id]
            ids, gap = mapping.checks, mapping.gap
            checks = [by_id[key] for key in ids if key in by_id]
            verdict = "skip"
            detail = gap or "Mapped checks are unavailable for this target."
            if any(check.verdict == "fail" for check in checks):
                verdict, detail = "fail", "A mapped check failed."
            elif id == "DC-29" and checks:
                detail = f"{checks[0].detail} Full DC-29 evidence remains incomplete."
            elif (
                ids
                and not gap
                and len(checks) == len(ids)
                and all(c.verdict == "pass" for c in checks)
            ):
                verdict, detail = "pass", "Mapped simulated checks passed."
            rules.append(
                {
                    "id": id,
                    "groups": rule["tests"],
                    "checks": ids,
                    "pytest_tests": mapping.tests,
                    "checks_run": [check.id for check in checks],
                    "verdict": verdict,
                    "detail": detail,
                }
            )
        return json.dumps(
            {
                "suite": "nm-check 0.5 draft revision 3",
                "target": self.target,
                "evidence_grade": self.grade,
                "evidence_reference": self.evidence_reference,
                "evidence_source": "caller declaration" if self.evidence_reference else "runner",
                "groups": [
                    {"id": name, "pass": passed, "fail": failed, "skip": skipped}
                    for name, passed, failed, skipped in self.groups()
                ],
                "checks": [asdict(check) for check in self.checks],
                "rules": rules,
                "rule_coverage": rule_coverage(),
            },
            indent=2,
        )
