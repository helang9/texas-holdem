"""CASH-09A: the joint version, fixed path by path, and what a process really loaded of it. NOT RELEASED.

Issue #1, plan 8196768765 (1). Three things, none of which starts, registers or permits anything:

  the manifest   `RULES` is how the joint copy is put together - which commit each path is taken from - and
                 `MANIFEST` is the outcome, written out: every path with the full commit it comes from and the
                 SHA-256 of its bytes there. `rebuilt(tree)` makes it again from the commits, so the written one
                 can be held against them. Tests and stand-ins are no part of it: only `*.py` under PACKAGES.
                 `NEEDED` is, for each of the two entries, the paths it and the handover end come to through
                 their imports - those inside functions and those by name (`importlib.import_module("...")`)
                 too - found by reading the sources, never by running them (`needs`).
  the record     `watch(root)` puts a finder before the others. From then on a module of PACKAGES is loaded by a
                 loader that reads the file's bytes once, notes their SHA-256 and where they were, and compiles
                 those very bytes: what is noted is what runs, not what the disk says afterwards, and no cached
                 bytecode stands in. A module loaded before the watch has no note.
  the judgment   `judged(...)` goes through every module of PACKAGES the process holds and every path the entries
                 need, and says for each what is amiss, under a fixed word:

                     loaded   not_recorded        there before the watch: what it was read from is not known
                              outside_copy        read from a place that is not inside the copy
                              not_listed          a path the manifest does not have
                              bytes_differ        the bytes that were loaded are not the manifest's
                              not_source          not loaded from a source file at all
                     disk     changed_since_load  the file is no longer what was loaded from it
                     needed   not_listed / not_there / bytes_differ / not_read
                                                  a path an entry needs, as the copy has it now
                              gate_differs / gate_not_said
                                                  the gate a worker becomes is not the one the operations go by
                     imports  not_literal         an import by a name that is worked out: where it leads is unknown
                     versions not_fixed / unknown / differs
                                                  a dependency outside the copy: no version fixed for it, none
                                                  read, or another

                 It is clear only when nothing is amiss. A file that is right on the disk now says nothing for a
                 module loaded from other bytes before (`bytes_differ`, and the disk is not asked to excuse it).

What is NOT fixed here, each one a gap the judgment of the project's own copy shows until it is settled:

  * `D01` (`c785d58...`) is not a commit of this repository. Its `engine/game_engine.py` is held by its SHA-256,
    which is also that file's in #78; the other files of D01 cannot be held from here.
  * `VERSIONS` are those this joint copy was read on (8197417560), each exact: they fix this reproduction and are
    not the repository's requirement. Nothing here reads them off the machine: the caller hands in what it read.
  * This module is not in the manifest - a file cannot hold its own digest. Its digest is fixed elsewhere and
    handed in (`apart`), for the paths of `OUTSIDE` and no other.
  * It imports nothing of the project when it is loaded, so that a watch can begin before anything of it is
    there: loaded by its path under a name outside `PACKAGES`, it has every module - `training` itself too -
    loaded under the watch. What was there before is proven by nothing, whatever the disk says now; no name is
    let off (review 8198421806). The bytes the watcher itself runs from are vouched for by nobody here
    (`ATTESTED` is empty), so no judgment is the project's.
  * A record that was stopped, or whose place another watch of the same packages took, proves nothing any more.
  * A judgment is `checked` (the files, imports and versions, read) and `proven` (what was loaded, load by load);
    clear is both. A table with nothing loaded is checked at most.
  * A manifest or a record marked simulated makes the judgment simulated: clear or not, it says nothing of the
    project. `copy_evidence.VERIFIED` stays empty; nothing here adds to it.
"""

import ast
import hashlib
import importlib
import os
import sys
import threading
from dataclasses import dataclass
from importlib.abc import MetaPathFinder
from importlib.machinery import PathFinder, SourceFileLoader
from types import MappingProxyType

PACKAGES = ("agents", "analytics", "database", "engine", "solvers", "training")
ENTRIES = (("training.t0_timing",), ("training.cash_trial",))
# What stands between an entry and a worker, to the operations and the gate a worker becomes (CASH-10A): nothing an
# entry imports names the last three - whoever makes the operations does - and a host is made of them all the same.
HANDOVER = ("training.chunk_handover", "training.wire_handover", "training.host_adapter", "training.cgroup_system",
            "training.linux_ops", "training.linux_reads", "training.worker_gate")
# (the file that holds the digest, the name it has it under, the file it is the digest of): the gate is run by path in
# another process, where no watch sees it, and the operations go by this digest. It must be the one listed.
GATES = (("training/linux_ops.py", "GATE_SHA256", "training/worker_gate.py"),)

MAIN = "2bb148ee8ec052c4513b1eda0213584f628c606f"  # #78
WIRE = "ea75377dd893c598d16e8e1ca8dc63a42848f2cd"  # 10B, #84 with the branch on it that holds a call to one moment: a call's record handed out, a group ended, measured and taken away, over #81
BOOKING = "35d3e95135d43a7db3ce63f02cd3afb09a5a3b14"  # #51
RESUME = "7680f7e6dd01df1d9aee6d28b1c8682e9b6e6891"  # #20
LEDGER = "57a44494012eadfd4bd75ffcf88b60c695865388"  # #4
ASKED = "54dad5b08aae2b17a02919801ad3a6b5b6a66912"  # 10C: a call's line is booked with its trial and its group taken away after, over 10A

# In order. "all": every path of the commit. "missing": those of the commit no rule before it gave. A tuple: those
# paths, replacing what a rule before gave. (Review 8132134110 for the three of the books; 8196768765 for the rest.)
RULES = (
    (MAIN, "all"),
    (WIRE, ("training/group_supervisor.py", "training/cgroup_system.py", "training/call_record.py", "training/host_adapter.py",
            "training/wire_handover.py", "training/linux_ops.py", "training/linux_reads.py", "training/worker_gate.py")),
    (BOOKING, "missing"),
    (RESUME, "missing"),
    (LEDGER, ("database/cash_ledger.py",)),
    (ASKED, ("training/copy_evidence.py", "training/t0_timing.py", "training/cash_trial.py", "training/trial_guard.py", "training/prestart_check.py", "training/t0_entry.py",
             "training/chunk_handover.py")),
)

D01 = ("c785d58b6fa000222ef39bc075ec307693b4eb88", (("engine/game_engine.py", "a7e924860ce863d8deaf6e057ddea3a9eb74d890d2e2af7f53cb04675c17e50d"),))

# Dependencies outside the copy: the version each must be, or None where none is fixed anywhere. A version given
# with fewer parts holds for every version that begins with them.
# What this joint copy was read on (Codex, 8197417560) - each exact. It fixes this reproduction, not the repository's
# own requirements. A text ending in ".*" would be a rule by prefix; none of these is one.
VERSIONS = (("python", "3.12.14"), ("pokerkit", "0.7.8"), ("sqlite", "3.53.1"))
OUTSIDE = ("training/version_manifest.py",)  # the only paths a digest fixed elsewhere may be handed in for (`apart`)
ATTESTED = ()  # records whose watcher - this file, as it was really loaded - was verified apart from its caller: none is

# (path, commit, sha256) - written out by RULES from the commits; `rebuilt` makes it again.
MANIFEST = (
    ("agents/__init__.py", MAIN, "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"),
    ("agents/seat_policy.py", MAIN, "971d092fc0fdaa83e953c1677d4c838b32225b038353b4851281d29f5371182c"),
    ("agents/seat_table.py", MAIN, "dd83a9a2f174dd2db08f33451ee3624af9168503a1676dba10379455dda425d6"),
    ("analytics/__init__.py", MAIN, "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"),
    ("database/__init__.py", MAIN, "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"),
    ("database/cash_continuity.py", BOOKING, "445d07fa181c8a8e0d653edcefb21768ad44fd389c80f72457686cfceaef1ca0"),
    ("database/cash_feed.py", BOOKING, "44b0cb369f5456a6444ce873de780657f60670d91969a33f7d3a0dec73d8bc4c"),
    ("database/cash_leave.py", BOOKING, "d7129151d63e1c041cac29be56c8ec0e92d6641bef617e219257f5d288a41beb"),
    ("database/cash_ledger.py", LEDGER, "6a336bd109fdf79253cab5c0587720598cafde3f40ce971f59bb739a916392af"),
    ("database/cash_ledger_view.py", BOOKING, "fdc8861dde7545fd16bdf21f619440fe3e03b381de0aa71cded0fa538b2f3a83"),
    ("database/cash_rebuy.py", BOOKING, "085d23b0356419b7540ebabb3249758f08068360c0239b8ffc50c85c566beac7"),
    ("database/cash_rebuy_batch.py", BOOKING, "220f1b8f322bab01bb52191f5bac731f8ea77510e9d900d6e0afab91e1c492e2"),
    ("database/cash_rebuy_events.py", BOOKING, "a3a3189dc1d8e09e77035cebcbc0403f40d886d9270375935d4ea4202e011327"),
    ("database/cash_rebuy_leave.py", BOOKING, "b34ad5964d9c7c83aab29e5ff73aac35c73ace19c7ec28c03752d5285a8e25af"),
    ("database/cash_rebuy_progress.py", BOOKING, "945f8105215e1932eefff7784461b2435f92147d512ab3dea366cd54553fe61d"),
    ("database/cash_rebuy_reconcile.py", BOOKING, "ec3ea9c83f2ac697dc5350213bdb3be1ebd18ad97defd598213fcb4f61df0cd5"),
    ("database/cash_rebuy_resume.py", BOOKING, "dcbbaf52f7fbe788764064b0f88ac6c2f335d39cd497198ec10edfbb533d507e"),
    ("database/cash_rebuy_step.py", BOOKING, "cfdf64824023428eb33e3ee62637d373c56dfd1d5b8b4664e1157077e2c84fd7"),
    ("database/cash_reconcile.py", BOOKING, "71ded2fc16885947428bb3daf53d872cf9438630a3b6a59cff20365b4bd61cd9"),
    ("database/db_identity.py", BOOKING, "326e3a3a0d9258d01e0dbd391d97fef30dffa33df6928b89a24cb1bafd8b90e1"),
    ("database/hand_record.py", MAIN, "08a3f9c999a21849198d74d526efc65aeb45c16729f03ad31cdb01962735da97"),
    ("database/hand_settlement.py", BOOKING, "797d839979f7cc8303f7f9ecc44b358d79de4f3e07c32368149f303dc5023efa"),
    ("database/hand_store.py", BOOKING, "c5e24dfe2ed38aa2158d43244cbd76dc7c1e6c263192ee96ab41d4d4757be2d7"),
    ("database/referee_batch.py", MAIN, "3a8ac4ee4eb8254c44fff10282d322904551a5815a3f9bdae3cab186abcc1ea8"),
    ("database/referee_cash.py", MAIN, "c09bf56e2d8b677a77f5cd2c4916113a942075f32719d9005c93bd3bb6c0cb26"),
    ("database/referee_deal.py", MAIN, "4e67beee3fc83e01818c26ec4470be919074ca64acc3e20b1bb4515b1bc45f8d"),
    ("database/referee_ledger.py", MAIN, "e9f1d8586a9cc4bed11ab60398cc6882d9b7bb7fe0ebc7cf1a4c0f4c9bba227f"),
    ("database/referee_lookup.py", MAIN, "7771ba4cf2212f80e964cb87b087fc249838758e3c805a52f063804914fbe52f"),
    ("database/referee_rebuy_deal.py", MAIN, "aa04f642040130ecf882d51c895c47662557cadaea10e2d02bd679a3bc020392"),
    ("database/referee_rebuy_ledger.py", MAIN, "8e3e1173d90e00fe2f4e1f1de6843ec6ba58df1051cdb0574a01d1235a3d7d04"),
    ("database/referee_record.py", MAIN, "4c472ec0b68bafb21b4a5425561ffacf2b042b43faeb4eb4fe965a43d7db90f9"),
    ("database/referee_resume.py", MAIN, "d181c509fc470acc95fb394204c98a4578ce9aa1cf24ab86f45027d36d76d539"),
    ("database/referee_session.py", MAIN, "1eb313bb0a023cdf36754eb463b703b876df8f291e0b4944ace01c6dcccc12fd"),
    ("database/referee_submit.py", MAIN, "70828c9cdd6e1077374ce15f62ae5d34c738451c6894ccc02fb0af26b279a57b"),
    ("engine/__init__.py", MAIN, "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"),
    ("engine/betting_engine.py", MAIN, "9cdb7468112197f1d1669fda9f87f31dca93c0c982fdc1e8c5deb8e3c2d83af5"),
    ("engine/game_engine.py", MAIN, "a7e924860ce863d8deaf6e057ddea3a9eb74d890d2e2af7f53cb04675c17e50d"),
    ("engine/hand_evaluator.py", MAIN, "a62375436ae7d10243213366b38567020051f690685c63e75a8dada84e3b29e9"),
    ("engine/side_pot.py", MAIN, "e8a398a7717fe3f57ca5681c01c87366bec9a20ac65c07aa7276c0f5b8a006d5"),
    ("solvers/__init__.py", MAIN, "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"),
    ("solvers/kuhn.py", MAIN, "055b12b826d2c7fb737175900e377c94fa582f6908e79c08da324a8a57b29de3"),
    ("training/__init__.py", MAIN, "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"),
    ("training/call_record.py", WIRE, "21449250dac019be1dba72cc1612a9ca1b1bf7adf684879a23784cdbee491f46"),
    ("training/candidate_update.py", MAIN, "94dedd3156a73b3c6e5c03a2a5d79deb3d59aa42e35eac6dfa98989436382426"),
    ("training/cash_flow.py", MAIN, "bea1836a3fadef6d6e91d480a05e7497c6239b07e26e75f9614aa1edd9b8fb49"),
    ("training/cash_scenarios.py", MAIN, "400decaf4860f6e71a19fb9eef185ce255ca6039c0a67cd02bfd755e57cccef1"),
    ("training/cash_sources.py", MAIN, "4e7d1f810f21f1699a803abb5e793f77fcb647addae91dbdf2b00f246697de31"),
    ("training/cash_trial.py", ASKED, "160c426926da2a6e2dfec586e2d073222ff415d57cbd0534dd66da1a2c140908"),
    ("training/cgroup_system.py", WIRE, "3e1221f97fc08b620f7b233b7e0ec201ae62de461deef7c87c06fc664ac3496b"),
    ("training/chunk_handover.py", ASKED, "27ed70e165a833ffd0d4e924b410fd1adefe71521664cde6a6fbf3f343dccde8"),
    ("training/copy_evidence.py", ASKED, "dbb71fc964064eb096d26dd14a10e743cf96aad52140b3f7251cfa02e4f5c834"),
    ("training/evaluation_report.py", MAIN, "1375b3dc408912da3ec645e19f80895c3d70d5130603499b38bff4f34fed8360"),
    ("training/evaluation_run.py", MAIN, "ce6ed03be91ebd027d0b2bfeefe784dde72baf62c2d82fa717bd9fc72913ea72"),
    ("training/first_trial_drill.py", MAIN, "9778d39b0d3636fc0831ac119ce17abdf00be5a84d6391c1209039ee2b0a74f2"),
    ("training/group_supervisor.py", WIRE, "355d2c0695ad7fc0fa237c06ed8d05b168a6ad0862f12caa1bf470581b28e1b8"),
    ("training/hand_evidence.py", MAIN, "47a6b7409fc2126d917e8560df6c33d17fb9a3da03d33520d0e8a3982b389bb6"),
    ("training/host_adapter.py", WIRE, "e126f877db2a0a34b363514dfdf8d5de96a3742a3b26f3f24c0d65f7cd8f619f"),
    ("training/joint_prestart.py", MAIN, "b7cdc6dd4f7a0396c8b52555f8e6e3ccd460b260355a81b30d45f7e4716b4ad9"),
    ("training/ledger_audit.py", MAIN, "c7d961531d678692bfe56c1a3076dc937cd24af0016dae42622219a3520a76e8"),
    ("training/linux_ops.py", WIRE, "7581356ef59742998e2a6dc978c12a9212a9230c9c04766de1227decd6726b86"),
    ("training/linux_reads.py", WIRE, "f3c7e89eb41e2aa07a837f88f57f1dfd977743eb87a12b6085ba8a9d707db2cf"),
    ("training/paired_update.py", MAIN, "9b32465314df6ace7f485d8b565fdfd47cd810a3509d07d7c8a6bbdbda4d9585"),
    ("training/prestart_check.py", ASKED, "fe4ae17da7114c600e5cca89c2addc700a484f0c0fc7c405201686d133675b71"),
    ("training/start_evidence.py", MAIN, "b5006d5dbe3b3d95486a8a552cd03aae808a9091991b9f76295894bbc449052f"),
    ("training/t0_entry.py", ASKED, "ee9894032fe83ad8f8b30bb0b5158497db5495b9c816548d0ec5a7c4b82e9a6e"),
    ("training/t0_timing.py", ASKED, "75769ee944261e2fd67dbd82e90d87349b54b0ab7d9db809d724bafc0bc6d69d"),
    ("training/table_run.py", MAIN, "09bc1bcf5cfadbb0d5544d5ec35009f3fd86006e175d419377e7689c15a5c9f0"),
    ("training/trial_guard.py", ASKED, "4fce5530da489b9f0257755e490ff0b9b1ac3e08365b533485ff54f3b03c929d"),
    ("training/wire_handover.py", WIRE, "bda330d430535ed7f415a9f1fefac6b8f38c39fc10f2d2777e94fb223a11ba0e"),
    ("training/worker_gate.py", WIRE, "a6629221cbbb71f49fe326e8f8f407096ca4b51f0900450021165f6362d154a7"),
)
# Per entry: the paths it and the handover end need - `needs` over the manifest's own sources.
NEEDED = (
    (
        "agents/__init__.py",
        "agents/seat_policy.py",
        "agents/seat_table.py",
        "database/__init__.py",
        "database/cash_continuity.py",
        "database/cash_feed.py",
        "database/cash_ledger.py",
        "database/cash_ledger_view.py",
        "database/cash_rebuy.py",
        "database/cash_rebuy_batch.py",
        "database/cash_rebuy_events.py",
        "database/cash_rebuy_leave.py",
        "database/cash_rebuy_progress.py",
        "database/cash_rebuy_reconcile.py",
        "database/cash_rebuy_resume.py",
        "database/cash_rebuy_step.py",
        "database/cash_reconcile.py",
        "database/db_identity.py",
        "database/hand_record.py",
        "database/hand_settlement.py",
        "database/hand_store.py",
        "database/referee_batch.py",
        "database/referee_deal.py",
        "database/referee_ledger.py",
        "database/referee_rebuy_deal.py",
        "database/referee_rebuy_ledger.py",
        "database/referee_record.py",
        "database/referee_resume.py",
        "database/referee_session.py",
        "database/referee_submit.py",
        "engine/__init__.py",
        "engine/betting_engine.py",
        "engine/game_engine.py",
        "engine/hand_evaluator.py",
        "engine/side_pot.py",
        "training/__init__.py",
        "training/call_record.py",
        "training/candidate_update.py",
        "training/cash_flow.py",
        "training/cash_scenarios.py",
        "training/cash_sources.py",
        "training/cash_trial.py",
        "training/cgroup_system.py",
        "training/chunk_handover.py",
        "training/copy_evidence.py",
        "training/evaluation_report.py",
        "training/evaluation_run.py",
        "training/first_trial_drill.py",
        "training/group_supervisor.py",
        "training/hand_evidence.py",
        "training/host_adapter.py",
        "training/joint_prestart.py",
        "training/ledger_audit.py",
        "training/linux_ops.py",
        "training/linux_reads.py",
        "training/paired_update.py",
        "training/prestart_check.py",
        "training/start_evidence.py",
        "training/t0_entry.py",
        "training/t0_timing.py",
        "training/table_run.py",
        "training/trial_guard.py",
        "training/wire_handover.py",
        "training/worker_gate.py",
    ),
    (
        "agents/__init__.py",
        "agents/seat_policy.py",
        "agents/seat_table.py",
        "database/__init__.py",
        "database/cash_continuity.py",
        "database/cash_feed.py",
        "database/cash_ledger.py",
        "database/cash_ledger_view.py",
        "database/cash_rebuy.py",
        "database/cash_rebuy_batch.py",
        "database/cash_rebuy_events.py",
        "database/cash_rebuy_leave.py",
        "database/cash_rebuy_progress.py",
        "database/cash_rebuy_reconcile.py",
        "database/cash_rebuy_resume.py",
        "database/cash_rebuy_step.py",
        "database/cash_reconcile.py",
        "database/db_identity.py",
        "database/hand_record.py",
        "database/hand_settlement.py",
        "database/hand_store.py",
        "database/referee_batch.py",
        "database/referee_deal.py",
        "database/referee_ledger.py",
        "database/referee_rebuy_deal.py",
        "database/referee_rebuy_ledger.py",
        "database/referee_record.py",
        "database/referee_resume.py",
        "database/referee_session.py",
        "database/referee_submit.py",
        "engine/__init__.py",
        "engine/betting_engine.py",
        "engine/game_engine.py",
        "engine/hand_evaluator.py",
        "engine/side_pot.py",
        "training/__init__.py",
        "training/call_record.py",
        "training/candidate_update.py",
        "training/cash_flow.py",
        "training/cash_scenarios.py",
        "training/cash_sources.py",
        "training/cash_trial.py",
        "training/cgroup_system.py",
        "training/chunk_handover.py",
        "training/copy_evidence.py",
        "training/evaluation_report.py",
        "training/evaluation_run.py",
        "training/first_trial_drill.py",
        "training/group_supervisor.py",
        "training/hand_evidence.py",
        "training/host_adapter.py",
        "training/joint_prestart.py",
        "training/ledger_audit.py",
        "training/linux_ops.py",
        "training/linux_reads.py",
        "training/paired_update.py",
        "training/prestart_check.py",
        "training/start_evidence.py",
        "training/t0_entry.py",
        "training/t0_timing.py",
        "training/table_run.py",
        "training/trial_guard.py",
        "training/wire_handover.py",
        "training/worker_gate.py",
    ),
)


def _ours(path):
    return type(path) is str and path.endswith(".py") and path.partition("/")[0] in PACKAGES and "/tests/" not in "/" + path


def rebuilt(tree):
    """The manifest made again by RULES. `tree(commit)` gives {path under lab: bytes} of that commit."""
    found = {}
    for commit, what in RULES:
        files = {path: data for path, data in tree(commit).items() if _ours(path)}
        if what == "all":
            take = sorted(files)
        elif what == "missing":
            take = sorted(path for path in files if path not in found)
        else:
            take = list(what)
        for path in take:
            found[path] = (commit, hashlib.sha256(files[path]).hexdigest())  # a path a rule names and the commit lacks: KeyError
    return tuple((path, *found[path]) for path in sorted(found))


# ------------------------------------------------------------------------------------- what a source imports


def _inside(root, path):
    """As `copy_evidence._inside`, which is not imported here: nothing of the project's may be, before the watch."""
    if type(path) is not str or not path or "\0" in path or os.path.isabs(path) or path.startswith(("/", "\\")):
        return None
    parts = path.split("/")
    if any(part in ("", ".", "..") or "\\" in part for part in parts):
        return None
    base = os.path.realpath(root, strict=True)
    said = os.path.join(base, *parts)
    real = os.path.realpath(said, strict=True)
    return said if os.path.commonpath((base, real)) == base and real != base else None


def _path_of(name, listed):
    flat = name.replace(".", "/")
    for path in (flat + "/__init__.py", flat + ".py"):  # a package before a module of its name, as the import system has it
        if path in listed:
            return path
    return None


def imports_of(source, name, package, packages=PACKAGES):
    """(the project's modules a source may import, the other top names it imports, how many imports are by a name
    that is worked out). Read, not run: every `import` wherever it stands, and `import_module`/`__import__`."""
    sure, maybe, other, loose = _imports(source, name, package, packages)
    return sure | maybe, other, loose


_IMPORTERS = ("import_module", "__import__")


def _importer(node, names):
    return node.id in names if isinstance(node, ast.Name) else isinstance(node, ast.Attribute) and node.attr in _IMPORTERS


def _imports(source, name, package, packages):
    """As `imports_of`, with the project's modules in two: `sure` - named as a module, by `import a.b`, by the
    `a.b` of `from a.b import c`, or by a literal handed to `import_module` - and `maybe`, the `a.b.c` of
    `from a.b import c`, which is a module or a name in one."""
    mine, maybe, other, loose = set(), set(), set(), 0
    base = name if package else name.rpartition(".")[0]

    def note(full):
        top = full.partition(".")[0]
        if top in packages:
            parts = full.split(".")
            mine.update(".".join(parts[:end]) for end in range(1, len(parts) + 1))
        elif top and top not in sys.stdlib_module_names:
            other.add(top)

    tree = ast.parse(source)
    names, called_by = {"import_module", "__import__"}, set()
    for node in ast.walk(tree):  # `from importlib import import_module as im`: `im` imports too, wherever it stands
        if isinstance(node, ast.ImportFrom) and not node.level and node.module in ("importlib", "builtins"):
            names.update(one.asname for one in node.names if one.name in _IMPORTERS and one.asname)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for one in node.names:
                note(one.name)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                parts = base.split(".")
                if node.level - 1 > len(parts):
                    loose += 1
                    continue
                stem = ".".join(parts[:len(parts) - (node.level - 1)])
                if not stem:  # above the top package: no such place
                    loose += 1
                    continue
                full = stem + ("." + node.module if node.module else "")
            else:
                full = node.module or ""
            note(full)
            for one in node.names:  # each may be a module of its own
                if full.partition(".")[0] not in packages:
                    continue
                if one.name == "*":
                    loose += 1  # whatever `__all__` says there: modules of their own among them, it may be
                else:
                    maybe.add(full + "." + one.name)
        elif isinstance(node, ast.Call) and _importer(node.func, names):
            called_by.add(id(node.func))
            first = node.args[0] if node.args else None
            if isinstance(first, ast.Constant) and type(first.value) is str and not first.value.startswith("."):
                note(first.value)
                loose += len(node.args) > 1 or bool(node.keywords)  # `fromlist`, `level`, a package: more, or another, is meant
            else:
                loose += 1
    # An importer that is named and not called there - given another name, handed on, asked for by `getattr` - may
    # import anything by whatever it is called afterwards: not made out here, so said (review 8198938959).
    loose += sum(1 for node in ast.walk(tree) if (isinstance(node, (ast.Name, ast.Attribute)) and _importer(node, names) and id(node) not in called_by)
                 or (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "getattr"
                     and any(isinstance(one, ast.Constant) and one.value in _IMPORTERS for one in node.args)))
    return mine, maybe - mine, other, loose


def needs(entries, sources, packages=PACKAGES):
    """(paths, other top names, [(path, why)]) for what `entries` come to through their imports. `sources` is
    {path: bytes}. A name that is a module or a name in one (`from a import b`) and is no path is taken for a
    name; one that can only be a module and is no path is `no_such_module` (review 8197417560)."""
    paths, other, amiss, todo, sure = set(), set(), [], [name for name in entries], set()
    for name in entries:
        if _path_of(name, sources) is None:
            amiss.append((name.replace(".", "/") + ".py", "not_listed"))
    seen = set()
    while todo:
        name = todo.pop()
        if name in seen:
            continue
        seen.add(name)
        path = _path_of(name, sources)
        if path is None:
            continue
        paths.add(path)
        try:
            mine, maybe, more, loose = _imports(sources[path], name, path.endswith("/__init__.py"), packages)
            sure |= mine
            mine = mine | maybe
        except Exception:  # noqa: BLE001 - a source that cannot be read as one
            amiss.append((path, "not_read"))
            continue
        if loose:
            amiss.append((path, "not_literal"))
        other |= more
        parts = name.split(".")
        todo.extend(".".join(parts[:end]) for end in range(1, len(parts)))  # its packages are loaded with it
        todo.extend(mine)
    # Asked at the end, of all that was named for certain anywhere: a name met first as one that may be only a name,
    # and only later as a module, is not passed over for having been met (review 8198421806).
    amiss.extend((name.replace(".", "/") + ".py", "no_such_module") for name in sure if _path_of(name, sources) is None)
    return tuple(sorted(paths)), tuple(sorted(other)), tuple(sorted(set(amiss)))


def expected(manifest=None, needed=None, simulated=False):
    """The manifest as `copy_evidence.Expected`: for each commit the files it gives, and each entry's paths."""
    from training.copy_evidence import Expected

    manifest, needed, held = MANIFEST if manifest is None else manifest, NEEDED if needed is None else needed, {}
    for path, commit, digest in manifest:
        held.setdefault(commit, []).append((path, digest))
    return Expected(tuple((commit, tuple(files)) for commit, files in held.items()), tuple(needed), simulated)


# ------------------------------------------------------------------------------------- the record of what is loaded


class Record:
    def __init__(self, root, packages):
        self.root, self.packages = os.path.realpath(root, strict=True), tuple(packages)
        self.loaded, self.odd, self._finder = {}, {}, None  # `loaded`: the last load of each name
        self.history, self.objects, self.before = [], {}, ()  # every load, in order; the module each ran in; what was there first
        self.loaders, self.ended = {}, None  # the loader each name was loaded by; why this record is over, once it is
        self.sealed = None  # {path: sha256} once sealed: see `seal`
        self.asking = threading.Lock()  # one judgment of a record at a time: see `standing`


NOTHING = MappingProxyType({})  # sealed to nothing: no load at all


class Sealed(ImportError):
    """A load that a sealed record does not let happen: nothing of it was run."""


def seal(record, manifest):
    """From now on a module of the watched packages is loaded only if it is the first of its name, from its own
    file of the manifest, with the bytes listed: anything else is `Sealed` as it is imported, before a line of it
    is run, and is amiss for good (review 8199644533).

    An asking can only say what had been loaded by then, and one more asking only moves the gap after it. This
    turns it round: once what is loaded has been judged, what would make the judgment untrue does not happen, at
    whatever point between two askings it is tried. Stopping the watch does not lift it, and no other watch of the
    packages is begun over it. It holds for imports and reloads - what Python loads modules by. It is no guard
    against code of this process that writes over a module's names, or puts an object or a finder of its own into
    `sys.modules` or `sys.meta_path`: those are seen at the next asking or, written over in
    place, not at all.

    A record is sealed to one manifest, the first that what is loaded was judged clear by, and to no other after
    it (review 8200492309): False, and nothing is changed, when another is handed in."""
    held = {path: digest for path, _, digest in manifest}
    if record.sealed:
        return record.sealed == held
    record.sealed = MappingProxyType(held)
    return True


def void(record):
    """Why nothing more may be let go on this record, or None - from what it holds in memory: no file, no call to
    anything handed in. A refused load is one from the moment it was refused, whoever caught it."""
    if record.odd:
        return next(iter(record.odd.values()))
    return _over(record)


class _Loader(SourceFileLoader):
    def __init__(self, name, path, record):
        super().__init__(name, path)
        self._record = record

    def get_code(self, fullname):
        path = self.get_filename(fullname)
        data = self.get_data(path)  # read once: these bytes are noted, and these are compiled - no cached bytecode
        if self._record.sealed is not None:
            self._allowed(fullname, path, data)
        self._record.loaded[fullname] = (os.path.realpath(path), hashlib.sha256(data).hexdigest())
        self._record.history.append((fullname, *self._record.loaded[fullname]))  # a later load does not take an earlier one away
        return compile(data, path, "exec", dont_inherit=True)

    def _allowed(self, name, path, data):
        record = self._record
        mine = _path_of(name, record.sealed)
        place = None if mine is None else _inside(record.root, mine)
        if name in record.loaded or place is None or os.path.realpath(path) != os.path.join(record.root, *mine.split("/")) \
                or hashlib.sha256(data).hexdigest() != record.sealed[mine]:
            record.odd[name] = "refused_sealed"
            raise Sealed(f"{name}: sealed", name=name)

    def exec_module(self, module):
        record, name = self._record, module.__name__
        before = [(kept, name in kept, kept.get(name)) for kept in (record.objects, record.loaders)]
        record.objects[name], record.loaders[name] = module, self
        try:
            super().exec_module(module)
        except Sealed:  # nothing was run: what was noted of the one before stands
            for kept, had, was in before:
                if had:
                    kept[name] = was
                else:
                    del kept[name]
            raise


class _Finder(MetaPathFinder):
    def __init__(self, record):
        self._record = record

    def find_spec(self, name, path=None, target=None):
        if name.partition(".")[0] not in self._record.packages:
            return None
        spec = PathFinder.find_spec(name, path, target)
        if spec is None:
            return None
        if type(spec.loader) is SourceFileLoader and type(spec.origin) is str:
            spec.loader = _Loader(name, spec.origin, self._record)
        else:
            self._record.odd[name] = "not_source"
            if self._record.sealed is not None:
                raise Sealed(f"{name}: sealed", name=name)
        return spec


def watch(root, packages=PACKAGES):
    """From now on every module of `packages` this process loads is noted as it is read. The record."""
    record = Record(root, packages)
    for finder in sys.meta_path:
        if type(finder) is _Finder and set(finder._record.packages) & set(record.packages):
            if finder._record.sealed is not None:
                raise RuntimeError("sealed")
            finder._record.ended = finder._record.ended or "overtaken"  # what is loaded now is noted elsewhere: for good
    record.before = tuple(sorted(name for name in list(sys.modules) if type(name) is str and name.partition(".")[0] in record.packages))
    record._finder = _Finder(record)
    sys.meta_path.insert(0, record._finder)
    return record


def load_all(record, needed=NEEDED):
    """Have every path the entries need loaded now, under the watch, before the version is judged the first time: how
    many modules were noted for it. Several are imported only where they are used - the booking of the first hand of
    all is one - and a module that comes in after the judgment is a change to it (`light`), though its bytes are the
    manifest's: an entry would end at its second part. Nothing is excused here; what is loaded is judged as ever."""
    if record.sealed is not None or _over(record) is not None:
        raise RuntimeError("sealed" if record.sealed is not None else _over(record))
    before = len(record.history)
    for path in sorted({path for one in needed for path in one}):
        name = path[:-3].replace("/", ".")
        importlib.import_module(name.removesuffix(".__init__"))
    return len(record.history) - before


def unwatch(record):
    record.ended = record.ended or "stopped"  # whatever is loaded from now on, this record does not know of it
    if record.sealed is None and record._finder in sys.meta_path:  # (sealed, it stays where it is and refuses still)
        sys.meta_path.remove(record._finder)


# ------------------------------------------------------------------------------------- the judgment


@dataclass(frozen=True)
class Judgment:
    clear: bool  # checked and proven both
    project: bool  # clear, nothing marked simulated, and everything judged by is this module's own constant
    amiss: tuple  # (section, item, why), sorted
    loaded: tuple  # (module, path in the copy or None, sha256) for every load noted, in order
    checked: bool = False  # the files, the imports and the versions are the manifest's: read, nothing run
    proven: bool = False  # what this process loaded is noted, load by load, and is the manifest's - entries and all


def _version_fits(have, want):
    """Exactly the text fixed - or, where what is fixed ends in ".*", that and whatever follows a further dot."""
    if type(have) is not str or type(want) is not str:
        return False
    if want.endswith(".*"):
        return have == want[:-2] or have.startswith(want[:-1])
    return have == want


def _disk(root, path):
    try:
        place = _inside(root, path)
        if place is None:
            return None, "not_there"
        with open(place, "rb") as file:
            return file.read(), None
    except (FileNotFoundError, NotADirectoryError):
        return None, "not_there"
    except Exception:  # noqa: BLE001
        return None, "not_read"


def _over(record):
    """Why a record no longer says what is loaded, or None while it is the one the process asks first."""
    if record.ended is not None:
        return record.ended
    return None if sys.meta_path and sys.meta_path[0] is record._finder else "not_asked_first"


_STATIC = ("disk", "needed", "imports", "versions", "apart", "judgment")


def judged(record, manifest, modules, versions, wanted, entries, handover=HANDOVER, apart=(), simulated=False, outside=OUTSIDE):
    """See the module. `modules` is what the process holds ({name: module}, `sys.modules`), `versions` what was read
    of the dependencies outside the copy ({name: text}), `wanted` what each must be. Never raises for these.

    What was loaded is judged load by load (review 8197417560): a load that was not the manifest's stays amiss
    though the name was loaded again, dropped from the table, or stands for another object now; a name loaded twice
    is amiss whatever the bytes. What was there before the watch is proven by nothing. A record that is over, or
    is not the first the process asks, says nothing of what is loaded now. Each entry and each module of the
    handover must have been loaded under the watch: a table with nothing in it proves nothing."""
    try:
        listed = {path: digest for path, _commit, digest in manifest}
        amiss, loaded = set(), []
        if type(apart) is not tuple or type(outside) is not tuple:
            raise TypeError
        for pair in apart:
            path, digest = pair if type(pair) is tuple and len(pair) == 2 else (repr(pair), None)
            if path not in outside:
                amiss.add(("apart", str(path), "not_allowed"))  # only what is named as fixed elsewhere, not whatever is handed in
            elif path in listed or sum(1 for other in apart if type(other) is tuple and other[:1] == (path,)) != 1:
                amiss.add(("apart", path, "listed_twice"))
            elif type(digest) is not str or len(digest) != 64 or set(digest) - set("0123456789abcdef"):
                amiss.add(("apart", path, "no_digest"))
            else:
                listed[path] = digest
        if not entries or any(not one for one in entries):
            amiss.add(("judgment", "entries", "none"))
        if (why := _over(record)) is not None:
            amiss.add(("loaded", "record", why))
        held = {name for name in list(modules) if type(name) is str and name.partition(".")[0] in record.packages}
        noted = {}
        for name, place, digest in record.history:
            noted.setdefault(name, []).append((place, digest))
        for name in sorted(held | set(noted) | set(record.before) | set(record.odd)):
            if name in record.before:
                if name in noted:
                    amiss.add(("loaded", name, "loaded_twice"))
                amiss.add(("loaded", name, "before_watch"))  # though it is in the table no more, or the disk is right now
                continue
            if name in record.odd:
                amiss.add(("loaded", name, record.odd[name]))
                continue
            if name not in noted:
                amiss.add(("loaded", name, "not_recorded"))
                continue
            if len(noted[name]) != 1:
                amiss.add(("loaded", name, "loaded_twice"))
            if name not in held:
                amiss.add(("loaded", name, "dropped"))
            elif modules[name] is not record.objects.get(name):
                amiss.add(("loaded", name, "object_replaced"))
            elif getattr(getattr(modules[name], "__spec__", None), "loader", None) is not record.loaders.get(name):
                amiss.add(("loaded", name, "loaded_elsewhere"))  # the same object, run again by a loader that notes nothing
            for place, digest in noted[name]:
                inside = os.path.commonpath((record.root, place)) == record.root and place != record.root
                path = os.path.relpath(place, record.root).replace(os.sep, "/") if inside else None
                loaded.append((name, path, digest))
                if path is None:
                    amiss.add(("loaded", name, "outside_copy"))
                elif path not in listed:
                    amiss.add(("loaded", name, "not_listed"))
                elif path != _path_of(name, listed):
                    amiss.add(("loaded", name, "other_module_s_file"))  # a listed file, and not this name's (review 8198938959)
                elif listed[path] != digest:
                    amiss.add(("loaded", name, "bytes_differ"))
                if path is not None:
                    data, why = _disk(record.root, path)
                    if why is not None or hashlib.sha256(data).hexdigest() != digest:
                        amiss.add(("disk", path, "changed_since_load"))
        for name in sorted({name for one in entries for name in one} | set(handover)):
            if name not in noted or name not in held:
                amiss.add(("loaded", name, "not_loaded"))
        sources, other = {}, set()
        for path, digest in listed.items():
            data, why = _disk(record.root, path)
            if why is None and hashlib.sha256(data).hexdigest() == digest:
                sources[path] = data  # only what is the manifest's is read on: an unknown file's imports are not followed
        for one in entries:
            _, more, wrong = needs((*one, *handover), sources, record.packages)
            other |= set(more)
            amiss.update(("imports", path, why) for path, why in wrong if why == "not_literal")
            amiss.update(("needed", path, why) for path, why in wrong if why == "not_read")
            # Named as a module and nowhere in the manifest: needed, and not listed. (One that is listed and is
            # not on the disk as listed is said below, as not there or as other bytes.)
            amiss.update(("needed", path, "not_listed") for path, why in wrong
                         if why == "no_such_module" and path not in listed and path[:-3] + "/__init__.py" not in listed)
        for path in sorted({path for one in entries for path in _reach((*one, *handover), listed, sources, record.packages)}):
            if path not in listed:
                amiss.add(("needed", path, "not_listed"))
            elif path not in sources:
                data, why = _disk(record.root, path)
                amiss.add(("needed", path, why or "bytes_differ"))
        for holder, name, gate in GATES:
            if holder in sources:  # (one that is not there, or not as listed, is said above)
                said = _text_of(sources[holder], name)
                if said is None or said != listed.get(gate):
                    amiss.add(("needed", gate, "gate_not_said" if said is None else "gate_differs"))
        fixed = dict(wanted)
        for name in sorted(set(fixed) | other):
            want, have = fixed.get(name), versions.get(name) if type(versions) is dict else None
            if want is None:
                amiss.add(("versions", name, "not_fixed"))
            elif have is None:
                amiss.add(("versions", name, "unknown"))
            elif not _version_fits(have, want):
                amiss.add(("versions", name, "differs"))
        checked = not any(part in _STATIC for part, _, _ in amiss)
        proven = not any(part == "loaded" for part, _, _ in amiss)
        clear = checked and proven and not amiss
        ours = (manifest is MANIFEST and tuple(entries) == ENTRIES and tuple(handover) == HANDOVER and tuple(wanted) == VERSIONS
                and record.packages == PACKAGES and modules is sys.modules and outside is OUTSIDE
                and any(record is one for one in ATTESTED))
        return Judgment(clear, clear and simulated is False and ours, tuple(sorted(amiss)), tuple(loaded), checked, proven)
    except Exception:  # noqa: BLE001 - not judged is not clear
        return Judgment(False, False, (("judgment", "", "bad_input"),), ())


def _text_of(source, name):
    """The one text a source gives a name at its top, read and not run; None when it is given none, more than one, or
    something that is worked out."""
    given = [node for node in ast.walk(ast.parse(source)) if isinstance(node, (ast.Name, ast.arg, ast.alias))
             and name == (node.id if isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load) else getattr(node, "asname", None) or getattr(node, "name", None))]
    held = [node.value for node in ast.parse(source).body if isinstance(node, ast.Assign) and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name) and node.targets[0].id == name]
    return held[0].value if len(given) == len(held) == 1 and isinstance(held[0], ast.Constant) and type(held[0].value) is str else None


def _reach(names, listed, sources, packages):
    """Every path `names` come to: through the sources that are the manifest's, and - where a file is missing or is
    not the manifest's - at least that file itself, so that it is said."""
    found, todo, seen = set(), list(names), set()
    while todo:
        name = todo.pop()
        if name in seen:
            continue
        seen.add(name)
        path = _path_of(name, listed)
        if path is None:
            if name in names:
                found.add(name.replace(".", "/") + ".py")
            continue
        found.add(path)
        parts = name.split(".")
        todo.extend(".".join(parts[:end]) for end in range(1, len(parts)))
        if path in sources:
            try:
                todo.extend(imports_of(sources[path], name, path.endswith("/__init__.py"), packages)[0])
            except Exception:  # noqa: BLE001, S112 - said by `needs` as not_read
                continue
    return found


def standing(record, manifest, versions, wanted, entries, **more):
    """For `copy_evidence.Source.loaded`: asked with nothing, it judges anew - what the process holds now, the
    disk now, `versions()` now - and gives None when that is clear, else the first thing amiss as one word.

    The record is sealed to the manifest the first time it is clear by it, and stays so (`seal`): a manifest that
    does not stand opens nothing, and another manifest than the first is `manifest_differs`. `void()` is what a
    release or a result is held to last of all: a word from the moment a load was refused or the watch ended.

    Its `light()` is for between whole judgments: None while nothing has been loaded since the last one that was
    clear and every module noted then is still the object under its name - no file is read - else a word."""
    last = {"marks": None}

    def marks():
        held = tuple(sorted(name for name in list(sys.modules) if type(name) is str and name.partition(".")[0] in record.packages))
        return (len(record.history), len(record.odd), held, tuple(id(sys.modules.get(name)) for name in held),
                all(sys.modules.get(name) is module and getattr(getattr(module, "__spec__", None), "loader", None) is record.loaders.get(name)
                    for name, module in list(record.objects.items())))

    def asked():
        last["marks"] = None
        if not record.asking.acquire(blocking=False):
            return "being_judged"  # by another asking, or inside this one: what it seals is not this one's to lift
        try:
            if record.sealed and not seal(record, manifest):
                return "manifest_differs"  # sealed to another: neither judged by this one nor opened to it
            if record.sealed is None:
                record.sealed = NOTHING  # while it is judged nothing is loaded at all: not by a manifest that may not stand
            before = marks()
            found = judged(record, manifest, sys.modules, versions(), wanted, entries, **more)
            if found.clear:
                if marks() != before:
                    return "loaded_changed"  # loaded, or refused, while it was judged: not what was judged
                seal(record, manifest)  # from nothing to this, and never open between
                last["marks"] = before
                return None
        finally:
            if record.sealed is NOTHING:
                record.sealed = None
            record.asking.release()
        section, _, why = found.amiss[0]
        return why if why.startswith(section) else f"{section}_{why}"

    def light():
        if last["marks"] is None:
            return "loaded_not_judged"
        if (why := _over(record)) is not None:
            return f"record_{why}"
        return None if marks() == last["marks"] else "loaded_changed"

    asked.light, asked.void = light, lambda: void(record)
    asked.void.record = record  # for whoever must know at one moment what this and others have come to
    return asked


def source_of(root, host, simulated=False):
    """A `copy_evidence.Source` on this manifest and a copy at `root`. Verified by nobody: it is not in VERIFIED."""
    from training.copy_evidence import Copy, Source

    return Source(expected(simulated=simulated), Copy(root, simulated), host)
