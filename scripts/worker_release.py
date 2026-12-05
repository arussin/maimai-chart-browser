"""Worker-only gates shared by the release driver, recorder and archiver.

No account calls. Observations and approvals are explicit owner inputs. Recovery
is an append-only sequence, independent of the original forward records.
"""

from pathlib import Path

from scripts import prepare_interface_release as tool
from scripts import site_worker as site

# Driver operations receive their caller explicitly to keep this module below the driver.


def preparation(d, release, spec, value, *, retained=False):
    staging = spec.get("environment") == "staging-rehearsal"
    expected = "maimai-" + ("interface" if spec["kind"] == "interface" else "data") + "-release-2"
    if staging:
        expected = "maimai-staging-rehearsal-1"
    tool.require(
        value.get("schema") == expected
        and value.get("release_mode") == "worker-only"
        and value.get("environment") == spec.get("environment")
        and spec.get("environment") in ("production", "staging-rehearsal")
        and value.get("worker") == d.preparation_worker(spec)
        and value.get("base_version") == spec["worker"]["base_version"]
        and value.get("source_commit") == spec["expected_commit"]
        and value.get("source") == spec["source"]
        and value.get("root") == str(release / "public")
        and value.get("base_release") == spec["base_release"]
        and "base_deployment" not in value,
        "Worker-only preparation does not agree with the specification",
    )
    if staging:
        from scripts import staging_rehearsal

        # The driver has just verified public/ against the bound inventory. The
        # assembler established staging policy; recheck its retained bindings here.
        staging_rehearsal.binding(release, value)
    else:
        transition_binding(d, release, spec, value, retained=retained)
    if spec["kind"] == "interface":
        tool.require(value.get("base_commit") == spec["base_commit"], "Base commit differs")
    else:
        tool.require(value.get("candidate_run") == spec["run"], "Catalog candidate differs")


def transition_binding(d, release, spec, value, *, retained):
    acceptance = (
        release / "transition-acceptance.json" if retained else Path(spec["transition_acceptance"])
    )
    tool.require(
        value.get("transition_acceptance_sha256") == d.digest(acceptance),
        "Transition acceptance changed",
    )


def capacity_binding(d, release, state):
    prepared = tool.read(release / "preparation.json")
    if state["spec"].get("environment") == "staging-rehearsal":
        from scripts import staging_rehearsal

        return staging_rehearsal.binding(release, prepared)
    tool.require(
        prepared.get("environment") == "production" and not tool.is_staging_site(release),
        "Staging cannot supply a production release chain",
    )
    tool.require(
        not (release / "staging-waivers.json").exists()
        and "staging_waivers_sha256" not in prepared
        and "staging_baseline_checks_sha256" not in prepared,
        "Production cannot carry staging waivers or manual baseline lineage",
    )
    capacity = {}
    if state["spec"]["kind"] == "catalog":
        from maimai_intelligence.publication_capacity import read_capacity_review

        path = release / "capacity/review.json"
        tool.require(
            state.get("capacity_checked_at") == prepared.get("capacity_checked_at")
            and state.get("capacity_review_sha256") == prepared.get("capacity_review_sha256"),
            "Capacity preparation binding changed",
        )
        # Freshness belongs to preparation; later reads verify the same evidence.
        review = read_capacity_review(
            path, state["capacity_review_sha256"], now=d.moment(state["capacity_checked_at"])
        )
        tool.require(review.profile.name == "workers-paid-100000", "Capacity profile differs")
        tool.require(
            review.receipt()["account_id"] == state["spec"]["worker"]["account_id"]
            and review.receipt()["worker"] == state["spec"]["worker"]["name"],
            "Capacity target changed",
        )
        capacity["capacity_review_sha256"] = state["capacity_review_sha256"]
    return capacity


def approval_binding(d, release, state):
    prepared = tool.read(release / "preparation.json")
    return {
        **capacity_binding(d, release, state),
        "release_mode": "worker-only",
        "environment": state["spec"]["environment"],
        "release": str(release),
        "account_id": state["spec"]["worker"]["account_id"],
        "worker": state["spec"]["worker"]["name"],
        "driver_sha256": d.digest(release / "driver.json"),
        "preparation_sha256": state["preparation_sha256"],
        "inventory_sha256": state["inventory_sha256"],
        "worker_config_sha256": state["worker_config_sha256"],
        "base_version": state["spec"]["worker"]["base_version"],
        "worker_version": d.worker_version_record(release, state)["version_id"],
        "worker_version_sha256": d.digest(release / "worker-version.json"),
        **(
            {"transition_acceptance_sha256": prepared["transition_acceptance_sha256"]}
            if state["spec"]["environment"] == "production"
            else {}
        ),
    }


def approve(d, value, binding, after):
    tool.require(
        isinstance(value, dict)
        and set(value) == set(binding) | {"approved_by", "approved", "approved_at", "evidence"},
        "Approval has missing or unknown fields",
    )
    tool.require(
        all(value[key] == expected for key, expected in binding.items()), "Approval binding changed"
    )
    tool.require(
        value["approved_by"] == "Adam" and value["approved"] is True and d.named(value["evidence"]),
        "Record Adam's actual approval and its evidence",
    )
    tool.require(
        d.moment(value["approved_at"]) >= d.moment(after), "Approval predates checked evidence"
    )
    d.not_ahead(value["approved_at"], "The approval time")


def production_gate(d, release, state, value=None):
    value = tool.read(release / "production-gate.json") if value is None else value
    version = d.worker_version_record(release, state)
    approve(d, value["approval"], approval_binding(d, release, state), version["ran_at"])
    tool.require(
        value
        == {
            "schema": "maimai-worker-production-gate-1",
            "approval": value["approval"],
            "command": d.worker_argv(release, state, "worker-deploy", version["version_id"]),
        },
        "Production gate changed",
    )
    return value


def deployment(d, release, state, value=None, *, build=False):
    value = tool.read(release / "worker-deployment.json") if value is None else value
    version = d.worker_version_record(release, state)
    gate = production_gate(d, release, state)
    worker = state["spec"]["worker"]
    checks = d.stage_checks(value["checks"], release, state, "worker-deploy")
    if state["spec"].get("environment") == "staging-rehearsal":
        from scripts import staging_rehearsal

        staging_rehearsal.check_evidence(
            release, state, checks, "worker-deploy", version["version_id"]
        )
    recovery = value.get("recovery_record")
    recovery_gate = None
    if recovery is not None:
        actions(d, release, state)
        matches = [
            path for path in action_paths(release) if action_record_path(path).name == recovery
        ]
        tool.require(len(matches) == 1, "Unknown recovered deployment record")
        path = matches[0]
        latest = path, tool.read(path), tool.read(action_record_path(path))
        tool.require(
            latest[1]["stage"] == "worker-deploy",
            "Recovered deployment must name its recorded roll-forward",
        )
        recovery_gate = latest
        tool.require(
            latest[2]["receipt"] == value["receipt"] and latest[2]["checks"] == checks,
            "Recovered deployment differs from its action record",
        )
    command = recovery_gate[1]["command"] if recovery_gate else gate["command"]
    approval = recovery_gate[1]["approval"] if recovery_gate else gate["approval"]
    proof = d.checked_receipt(
        value["receipt"],
        release,
        state,
        "worker-deploy",
        command,
        value["released_at"],
        approval["approved_at"],
        bound=action_binding(d, release, state, recovery_gate[0], recovery_gate[1])
        if recovery_gate
        else None,
        versions=(approval["current_version"], approval["target_version"])
        if recovery_gate
        else None,
    )
    tool.require(
        proof["observed"].get("deployed")
        == {"worker": worker["name"], "version": version["version_id"]},
        "The command did not report the approved version deployed",
    )
    if recovery_gate:
        _, rollback = recovery_source(d, release, state, recovery_gate[1]["history_check"])
        evidence = "the preserved first deploy evidence, through " + recovery
    else:
        rollback, evidence = d.replaced_version(worker, version["version_id"], proof, checks)
    tool.require(d.named(value.get("released_by")), "Name who ran the deploy")
    spec = state["spec"]
    expected = {
        "schema": "maimai-worker-deployment-2",
        "release_mode": "worker-only",
        "environment": state["spec"]["environment"],
        "worker": worker["name"],
        "version_id": version["version_id"],
        "rollback_version": rollback,
        "rollback_evidence": evidence,
        "serves_production": True,
        "released_at": value["released_at"],
        "released_by": value["released_by"],
        "command": command,
        "checks": checks,
        "receipt": proof,
        "approval": approval,
        "worker_version_sha256": d.digest(release / "worker-version.json"),
        "preparation_sha256": state["preparation_sha256"],
        "evidence_source": d.WORKER_EVIDENCE,
        "source_commit": spec["expected_commit"],
        "kind": spec["kind"],
        "inventory_sha256": state["inventory_sha256"],
        "manifest_sha256": d.digest(release / "public/manifest.json"),
        "files": state["verified"]["files"],
        "catalog_default": state["verified"]["catalog_default"],
        "next_release_base": str(release),
        "rollback_release": spec["base_release"],
        **{
            key: gate["approval"][key]
            for key in ("transition_acceptance_sha256", "staging_waivers_sha256")
            if key in gate["approval"]
        },
    }
    if spec["kind"] == "catalog":
        expected["catalog"] = {
            "version": state["verified"]["catalog_default"],
            "update_run": spec["run"],
        }
    if recovery:
        expected["recovery_record"] = recovery
    tool.require(build or value == expected, "Worker deployment binding changed")
    return expected


def command_paths(release):
    paths = sorted(release.glob("command-*.json"))
    tool.require(
        [p.name for p in paths] == [f"command-{i:04d}.json" for i in range(1, len(paths) + 1)],
        "Command sequence has a gap",
    )
    return paths


def first_deploy(release):
    for path in command_paths(release):
        value = tool.read(path)
        tool.require(isinstance(value, dict), "Not a command receipt")
        if value.get("stage") != "worker-deploy":
            continue
        if value.get("outcome") == "not-started":
            tool.require(
                value.get("exit_code") is None
                and value.get("observed") == {}
                and value.get("output_lines") == 0,
                "Not-started deploy receipt contains execution evidence",
            )
        else:
            return path, value
    raise ValueError("Rollback requires the recorder's first deploy receipt")


def recovery_source(d, release, state, history):
    recorded = release / "worker-deployment.json"
    if recorded.exists():
        value = tool.read(recorded)
        tool.require(isinstance(value, dict), "Not a Worker deployment record")
        if "recovery_record" not in value:
            value = deployment(d, release, state)
            return {"record": recorded.name, "sha256": d.digest(recorded)}, value[
                "rollback_version"
            ]
    path, receipt = first_deploy(release)
    gate = production_gate(d, release, state)
    version = d.worker_version_record(release, state)["version_id"]
    observed = receipt.get("observed", {})
    tool.require(isinstance(observed, dict), "Receipt lacks what the command reported")
    replaced = observed.get("replaced")
    readable = (
        observed.get("deployed") == {"worker": state["spec"]["worker"]["name"], "version": version}
        and isinstance(replaced, list)
        and len(replaced) == 1
        and isinstance(replaced[0], dict)
        and replaced[0].get("percent") == 100
        and d.is_uuid(replaced[0].get("version"))
        and replaced[0]["version"] != version
    )
    if receipt.get("outcome") == "completed" and receipt.get("exit_code") == 0 and readable:
        d.checked_receipt(
            receipt,
            release,
            state,
            "worker-deploy",
            gate["command"],
            receipt["finished_at"],
            gate["approval"]["approved_at"],
        )
        target = replaced[0]["version"]
    else:
        tool.require(
            receipt.get("outcome") in ("started", "interrupted", "completed") and d.named(history),
            "Interrupted deploy requires an explicit deployment history check",
        )
        # Verify the same command, account, preparation and fresh pre-launch reading even
        # when there is no completed output to validate. Never promote it to success.
        tool.require(
            receipt.get("schema") == d.WORKER_ONLY_RECEIPT_SCHEMA
            and receipt.get("release") == str(release)
            and receipt.get("argv") == gate["command"]
            and receipt.get("bound") == d.receipt_binding(release, state, "worker-deploy")
            and receipt.get("account_id") == state["spec"]["worker"]["account_id"]
            and receipt.get("preparation_observed") == state["worker_hosting"]
            and d.moment(receipt.get("started_at")) >= d.moment(gate["approval"]["approved_at"]),
            "Interrupted deploy receipt binding changed",
        )
        site.checked_observation(
            receipt.get("worker_observed"),
            state["spec"]["worker"],
            d.target_host(state),
            d.moment(receipt["started_at"]),
            d.expected_versions(release, state, "worker-deploy"),
            site.MAX_ACTION_AGE,
        )
        target = state["spec"]["worker"]["base_version"]
    return {"record": path.name, "sha256": d.digest(path)}, target


def action_paths(release):
    paths = sorted(release.glob("worker-action-*-gate.json"))
    tool.require(
        [p.name for p in paths]
        == [f"worker-action-{i:04d}-gate.json" for i in range(1, len(paths) + 1)],
        "Recovery gate sequence has a gap",
    )
    tool.require(
        set(release.glob("worker-action-*.json"))
        <= set(paths) | {action_record_path(p) for p in paths},
        "Recovery record has no matching gate",
    )
    names = {p.name for p in paths}
    for path in command_paths(release):
        receipt = tool.read(path)
        tool.require(isinstance(receipt, dict), "Not a command receipt")
        bound = receipt.get("bound")
        tool.require(isinstance(bound, dict), "Command receipt lacks its binding")
        tool.require(
            receipt.get("stage") != "worker-rollback"
            or any(tool.read(p).get("stage") == "worker-rollback" for p in paths),
            "Rollback command history has no recovery gates",
        )
        tool.require(
            all(
                name in names
                for name in bound
                if name.startswith("worker-action-") and name.endswith("-gate.json")
            ),
            "Command receipt references a missing recovery gate",
        )
    return paths


def action_record_path(path):
    return path.with_name(path.name.replace("-gate.json", ".json"))


def recovery_manifest(d, release, state, stage, target, approval):
    if stage == "worker-deploy":
        return d.digest(release / "public/manifest.json")
    if target == state["spec"]["worker"]["base_version"]:
        return tool.read(release / "preparation.json")["base_manifest_sha256"]
    tool.require(
        d.named(approval.get("history_check"))
        and site.valid_digest(approval.get("target_manifest_sha256")),
        "An unexpected replaced version needs its retained manifest hash and history check",
    )
    candidate = d.digest(release / "public/manifest.json")
    changed = (
        state["spec"]["kind"] == "catalog"
        or candidate != tool.read(release / "preparation.json")["base_manifest_sha256"]
    )
    tool.require(
        not changed or approval["target_manifest_sha256"] != candidate,
        "Rollback target manifest must differ from the candidate manifest",
    )
    return approval["target_manifest_sha256"]


def recovery_after(d, release, source):
    value = tool.read(release / source["record"])
    after = value.get("released_at") or value.get("finished_at") or value["started_at"]
    for path in command_paths(release):
        receipt = tool.read(path)
        # Roll-forwards belong to the numbered recovery chain, not the initial deploy.
        if receipt.get("stage") == "worker-deploy" and not any(
            name.startswith("worker-action-") and name.endswith("-gate.json")
            for name in receipt["bound"]
        ):
            attempted = receipt.get("finished_at") or receipt.get("started_at")
            after = max(after, attempted, key=d.moment)
    return after


def actions(d, release, state):
    """Validate every numbered gate/record, including old cycles, before any new action."""
    previous = None
    latest = None
    for number, path in enumerate(action_paths(release), 1):
        tool.require(latest is None or latest[2] is not None, "An earlier recovery is unresolved")
        gate = tool.read(path)
        source, rollback = recovery_source(d, release, state, gate.get("history_check"))
        version = d.worker_version_record(release, state)
        stage = gate.get("stage")
        tool.require(
            stage in ("worker-rollback", "worker-deploy") and stage in d.stages(state),
            "Unknown recovery stage",
        )
        target = rollback if stage == "worker-rollback" else version["version_id"]
        current = version["version_id"] if stage == "worker-rollback" else rollback
        tool.require(
            latest is not None or stage == "worker-rollback", "First recovery must roll back"
        )
        if latest:
            tool.require(
                latest[1]["stage"] != stage, "Recovery must follow the last recorded action"
            )
        binding = {
            **approval_binding(d, release, state),
            "stage": stage,
            "target_version": target,
            "current_version": current,
            "source": source,
            "history_check": gate.get("history_check"),
            "previous_action_sha256": previous,
            "target_manifest_sha256": recovery_manifest(
                d, release, state, stage, target, gate["approval"]
            ),
        }
        after = latest[2]["released_at"] if latest else recovery_after(d, release, source)
        approve(d, gate["approval"], binding, after)
        observed = gate["worker_observed"]
        site.checked_observation(
            observed,
            state["spec"]["worker"],
            d.target_host(state),
            d.moment(gate["created_at"]),
            (current,),
            site.MAX_ACTION_AGE,
        )
        expected = {
            "schema": "maimai-worker-action-gate-1",
            "number": number,
            "stage": stage,
            "approval": gate["approval"],
            "history_check": gate.get("history_check"),
            "worker_observed": observed,
            "created_at": gate["created_at"],
            "command": d.worker_argv(release, state, stage, target),
        }
        tool.require(gate == expected and target != current, "Recovery gate changed")
        record_path = action_record_path(path)
        record = None
        if record_path.exists():
            record = action_record(d, release, state, path, gate, tool.read(record_path))
            previous = d.digest(record_path)
        latest = path, gate, record
    return latest


def action_binding(d, release, state, path, gate):
    return {
        **d.receipt_binding(release, state, gate["stage"]),
        path.name: d.digest(path),
        "source": gate["approval"]["source"],
        "previous_action_sha256": gate["approval"]["previous_action_sha256"],
    }


def action_record(d, release, state, path, gate, value, *, build=False):
    target, current = (gate["approval"][key] for key in ("target_version", "current_version"))
    receipt = d.checked_receipt(
        value["receipt"],
        release,
        state,
        gate["stage"],
        gate["command"],
        value["released_at"],
        gate["approval"]["approved_at"],
        bound=action_binding(d, release, state, path, gate),
        versions=(current, target),
    )
    tool.require(
        receipt["observed"].get("deployed")
        == {"worker": state["spec"]["worker"]["name"], "version": target}
        and receipt["observed"].get("replaced")
        in ([{"version": current, "percent": 100}], [{"version": target, "percent": 100}]),
        "Recovery output has the wrong target or replaced version",
    )
    checks = value["checks"]
    if state["spec"].get("environment") == "staging-rehearsal":
        from scripts import staging_rehearsal

        staging_rehearsal.check_evidence(release, state, checks, gate["stage"], target)
    # Rollback content is the retained base, not the candidate's manifest.
    if gate["stage"] == "worker-rollback":
        manifest = gate["approval"]["target_manifest_sha256"]
        tool.require(
            checks.get("manifest_sha256") == manifest
            and checks.get("live_manifest_sha256") == manifest,
            "Rollback manifest differs from the retained base",
        )
        tool.require(
            checks.get("passed") is True
            and isinstance(checks.get("checks"), dict)
            and all(v is True or d.named(v) for v in checks["checks"].values()),
            "Rollback checks failed",
        )
    else:
        d.stage_checks(checks, release, state, "worker-deploy")
    tool.require(
        all(
            d.named(checks["checks"].get(key)) or checks["checks"].get(key) is True
            for key in ("comparison", "deployment_status", "convergence")
        ),
        "Recovery needs comparison, deployment status and convergence checks",
    )
    tool.require(d.named(value.get("released_by")), "Name who ran recovery")
    expected = {
        "schema": "maimai-worker-action-1",
        "release_mode": "worker-only",
        "environment": state["spec"]["environment"],
        "number": gate["number"],
        "stage": gate["stage"],
        "version_id": target,
        "gate_sha256": d.digest(path),
        "released_at": value["released_at"],
        "released_by": value["released_by"],
        "receipt": receipt,
        "checks": checks,
    }
    tool.require(build or value == expected, "Recovery record changed")
    return expected


def stage_argv(d, release, state, stage):
    d.require_stage(state, stage)
    if stage == "worker-version":
        tool.require(
            not (release / "production-gate.json").exists(), "Production gate already exists"
        )
        tool.require(
            not (release / "worker-version.json").exists(), "Worker version already recorded"
        )
        return d.worker_argv(release, state, stage)
    latest = actions(d, release, state)
    if latest:
        tool.require(
            latest[2] is None and latest[1]["stage"] == stage,
            "Create a new recovery approval first",
        )
        return latest[1]["command"]
    tool.require(stage == "worker-deploy", "Record a rollback approval first")
    tool.require(
        not (release / "worker-deployment.json").exists(), "Worker deploy already recorded"
    )
    return d.worker_argv(
        release, state, stage, d.worker_version_record(release, state)["version_id"]
    )


def command(d, release, state, stage, approval, hosting):
    latest = actions(d, release, state)
    recovery = stage == "worker-rollback" or (stage == "worker-deploy" and latest is not None)
    if recovery:
        if latest and latest[2] is None:
            tool.require(
                approval is None or tool.read(approval) == latest[1]["approval"],
                "Recovery approval differs",
            )
        else:
            tool.require(
                approval is not None and hosting is not None,
                "Recovery requires its own approval and fresh hosting check",
            )
            value = tool.read(approval)
            source, target = recovery_source(d, release, state, value.get("history_check"))
            version = d.worker_version_record(release, state)["version_id"]
            current = version if stage == "worker-rollback" else target
            target = target if stage == "worker-rollback" else version
            tool.require(target != current, "Rollback target is already live")
            now = d.clock()
            seen = site.checked_hosting(
                tool.checked(hosting),
                state["spec"]["worker"],
                d.target_host(state),
                now,
                (current,),
                site.MAX_ACTION_AGE,
            )
            number = len(action_paths(release)) + 1
            gate = {
                "schema": "maimai-worker-action-gate-1",
                "number": number,
                "stage": stage,
                "approval": value,
                "history_check": value.get("history_check"),
                "worker_observed": seen,
                "created_at": site.stamp(now),
                "command": d.worker_argv(release, state, stage, target),
            }
            # Validate before writing, with the same bindings used by actions().
            binding = {
                **approval_binding(d, release, state),
                "stage": stage,
                "target_version": target,
                "current_version": current,
                "source": source,
                "history_check": value.get("history_check"),
                "previous_action_sha256": d.digest(action_record_path(latest[0]))
                if latest
                else None,
                "target_manifest_sha256": recovery_manifest(
                    d, release, state, stage, target, value
                ),
            }
            tool.require(
                (latest is None and stage == "worker-rollback")
                or (latest is not None and latest[1]["stage"] != stage),
                "Recovery sequence differs",
            )
            approve(
                d,
                value,
                binding,
                latest[2]["released_at"] if latest else recovery_after(d, release, source),
            )
            tool.save(release / f"worker-action-{number:04d}-gate.json", gate)
    elif stage == "worker-deploy":
        tool.require(hosting is None, "Supply hosting to the recorder for the forward deploy")
        tool.require(approval is not None, "Worker deployment requires Adam's approval input")
        gate = {
            "schema": "maimai-worker-production-gate-1",
            "approval": tool.read(approval),
            "command": stage_argv(d, release, state, stage),
        }
        production_gate(d, release, state, gate)
        path = release / "production-gate.json"
        if path.exists():
            tool.require(
                tool.read(path) == gate, "Production gate already records different inputs"
            )
        else:
            tool.save(path, gate)
    else:
        tool.require(
            approval is None and hosting is None, "Worker upload takes neither approval nor hosting"
        )
    argv = stage_argv(d, release, state, stage)
    print(d.powershell(argv))
    print(
        "Run it with: python -B -m scripts.run_release_command --release "
        + str(release)
        + " --stage "
        + stage
        + " --receipt NEW_FILE_OUTSIDE_THE_RELEASE.json"
        + (" --hosting HOSTING_CHECK_READ_JUST_NOW.json" if stage != "worker-version" else "")
    )


def runnable(d, release, state, stage, hosting, at):
    argv = stage_argv(d, release, state, stage)
    latest = actions(d, release, state)
    before, observed = None, None
    bound = d.receipt_binding(release, state, stage)
    if stage == "worker-version":
        tool.require(hosting is None, "Worker upload does not take hosting")
    else:
        gate = latest[1] if latest else production_gate(d, release, state)
        before = gate["approval"]["approved_at"]
        versions = (
            (gate["approval"]["current_version"], gate["approval"]["target_version"])
            if latest
            else d.expected_versions(release, state, stage)
        )
        tool.require(hosting is not None, "Give a fresh hosting check before deployment")
        observed = site.checked_hosting(
            tool.checked(hosting),
            state["spec"]["worker"],
            d.target_host(state),
            at,
            versions,
            site.MAX_ACTION_AGE,
        )
        if latest:
            bound = action_binding(d, release, state, latest[0], gate)
    return {
        "schema": d.WORKER_ONLY_RECEIPT_SCHEMA,
        "release": str(release),
        "stage": stage,
        "argv": argv,
        "bound": bound,
        "account_id": state["spec"]["worker"]["account_id"],
        "preparation_observed": state["worker_hosting"],
        "worker_observed": observed,
        "not_before": before,
        "read_by": None
        if observed is None
        else site.stamp(d.moment(observed["observed_at"]) + site.MAX_ACTION_AGE),
    }


def record(
    d, release, state, stage, deployment_id, checks_path, ran_at, released_by, version_id, receipt
):
    tool.require(
        deployment_id is None and d.is_uuid(version_id) and receipt is not None,
        "Worker stages require a version and recorder receipt, never a Pages deployment",
    )
    d.not_ahead(ran_at, "The time given for this stage")
    checks, proof = tool.read(checks_path), tool.read(receipt)
    latest = actions(d, release, state)
    if latest:
        tool.require(
            latest[2] is None
            and latest[1]["stage"] == stage
            and latest[1]["approval"]["target_version"] == version_id,
            "Recovery target or stage differs",
        )
        draft = {
            "receipt": proof,
            "checks": checks,
            "released_at": ran_at,
            "released_by": released_by,
        }
        value = action_record(d, release, state, latest[0], latest[1], draft, build=True)
        tool.save(action_record_path(latest[0]), value)
        if stage == "worker-deploy" and not (release / "worker-deployment.json").exists():
            draft["recovery_record"] = action_record_path(latest[0]).name
            tool.save(
                release / "worker-deployment.json", deployment(d, release, state, draft, build=True)
            )
    elif stage == "worker-version":
        stage_argv(d, release, state, stage)
        event = {
            "ran_at": ran_at,
            "reported_by": released_by,
            "preparation_sha256": state["preparation_sha256"],
            "evidence_source": d.WORKER_EVIDENCE,
        }
        d.record_worker(release, state, stage, version_id, checks, event, {"receipt": proof})
    else:
        tool.require(
            stage == "worker-deploy"
            and version_id == d.worker_version_record(release, state)["version_id"],
            "Deploy the approved version",
        )
        tool.require(
            not (release / "worker-deployment.json").exists(), "Worker deploy already recorded"
        )
        value = deployment(
            d,
            release,
            state,
            {"released_at": ran_at, "released_by": released_by, "checks": checks, "receipt": proof},
            build=True,
        )
        tool.save(release / "worker-deployment.json", value)


def retained_chain(d, release, state):
    for stage in d.stages(state):
        if stage == "worker-version":
            d.worker_version_record(release, state)
        elif stage == "worker-deploy":
            deployment(d, release, state)
    latest = actions(d, release, state)
    tool.require(
        latest is None or (latest[2] is not None and latest[1]["stage"] == "worker-deploy"),
        "Retain a successful forward release, not an unresolved or rolled-back release",
    )


def retention_path(release, *, new=False):
    first = release / "retention.json"
    later = sorted(release.glob("retention-*.json"))
    tool.require(
        [p.name for p in later] == [f"retention-{i:04d}.json" for i in range(1, len(later) + 1)],
        "Retention sequence has a gap",
    )
    if not first.exists():
        tool.require(not later, "Missing original retention receipt")
        return first
    return (
        release / f"retention-{len(later) + 1:04d}.json" if new else (later[-1] if later else first)
    )


def latest_action_sha(d, release, state):
    latest = actions(d, release, state)
    return d.digest(action_record_path(latest[0])) if latest and latest[2] else None


def retentions(d, release, state):
    """Validate the whole archive chain, even when a later recovery is pending."""
    last = retention_path(release)
    if not last.exists():
        return None
    actions(d, release, state)
    known = [None] + [
        d.digest(action_record_path(path))
        for path in action_paths(release)
        if action_record_path(path).exists() and tool.read(path)["stage"] == "worker-deploy"
    ]
    facts = deployment(d, release, state)
    previous, previous_index, value = None, -1, None
    for path in [release / "retention.json", *sorted(release.glob("retention-*.json"))]:
        value = tool.read(path)
        tool.require(
            isinstance(value, dict)
            and value.get("schema") == "maimai-release-retention-2"
            and value.get("release_mode") == "worker-only"
            and value.get("environment") == state["spec"]["environment"]
            and value.get("worker_deployment_sha256")
            == d.digest(release / "worker-deployment.json")
            and value.get("release_facts") == facts
            and value.get("previous_retention_sha256") == previous,
            "Retention binding changed",
        )
        tool.require(
            isinstance(value.get("archive"), str) and isinstance(value.get("archive_sha256"), str),
            "Retention archive fields are missing or invalid",
        )
        try:
            archive_sha = d.file_digest(value["archive"])
        except OSError as error:
            raise ValueError("Retained archive is missing or unreadable") from error
        tool.require(archive_sha == value["archive_sha256"], "Retained archive changed")
        action = value.get("latest_action_sha256")
        tool.require(action in known, "Retained recovery binding changed")
        index = known.index(action)
        tool.require(index > previous_index, "Retention requires a new recorded recovery action")
        previous, previous_index = d.digest(path), index
    return value


def status(d, release, state):
    actions(d, release, state)
    value = retentions(d, release, state)
    done = ["prepare"]
    for stage in d.stages(state):
        if stage == "worker-rollback":
            continue
        if stage == "worker-deploy":
            if not (release / "production-gate.json").exists():
                return {"complete": done, "next_gate": "Adam's production approval"}
            production_gate(d, release, state)
            done.append("production approval recorded")
        if not (release / d.RECORDS[stage]).exists():
            latest = actions(d, release, state)
            return {"complete": done, "next_gate": "recovery" if latest else stage + " and checks"}
        if stage == "worker-version":
            d.worker_version_record(release, state)
        else:
            deployment(d, release, state)
        done.append(stage + " recorded")
    latest = actions(d, release, state)
    if latest:
        done.append(
            "recovery " + str(latest[1]["number"]) + (" recorded" if latest[2] else " pending")
        )
        if latest[2] is None or latest[1]["stage"] == "worker-rollback":
            return {"complete": done, "next_gate": "recovery"}
    if value is None:
        return {"complete": done, "next_gate": "retain"}
    if value.get("latest_action_sha256") != latest_action_sha(d, release, state):
        return {"complete": done, "next_gate": "retain"}
    if state["spec"].get("environment") == "staging-rehearsal":
        return {
            "complete": [*done, "retained archive verified"],
            "next_gate": "record staging rehearsal results; no production evidence",
            "records": ["docs/STAGING_REHEARSAL.md"],
        }
    return {
        "complete": [*done, "retained archive verified"],
        "next_gate": "update production record and WORKSPACE-RETENTION.md",
        "records": [
            "docs/OWNER_PUBLICATION.md (current production link)",
            r"C:\Dev\maimai\WORKSPACE-RETENTION.md",
        ],
    }
