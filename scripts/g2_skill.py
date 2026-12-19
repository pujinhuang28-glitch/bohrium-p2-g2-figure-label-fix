#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""g2_skill.py - CLI for figure-label-fix-bilingual (G2 scientific figure text
correction and Chinese/English bilingual typesetting).

Two commands:
    prepare   parse /input (case.json + task.md + images), write the label
              ledger, the line-break/font/placement plan and one image-edit
              prompt per required language version; no image is generated here.
    finalize  validate the generated image(s), compare them with the source,
              and write label_check.{md,json,csv}, changes.json,
              verify_report.json and result.json (with all output_contract
              fields).

Standard library only; Pillow is optional and only widens pixel diffing.
Exit codes: 0 ok/complete, 2 partial, 1 fatal/usage error.
"""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse
import json
import os
import shutil
import tempfile
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import g2_core as core  # noqa: E402


def _say(msg: str, quiet: bool = False):
    if not quiet:
        print(msg, flush=True)


def _err(msg: str):
    print(msg, file=sys.stderr, flush=True)


def _read_json_file(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig")), None
    except Exception as exc:  # noqa: BLE001
        return None, str(exc)


def _find_case_task(input_dir: Path):
    case_path = None
    direct = input_dir / "case.json"
    if direct.is_file():
        case_path = direct
    else:
        for p in sorted(input_dir.glob("*.json")):
            obj, err = _read_json_file(p)
            if err or not isinstance(obj, dict):
                continue
            if any(core.norm_key(k) in (core.CASEID_KEYS | core.CONTRACT_KEYS | core.LABEL_CONTAINER_KEYS) for k in obj):
                case_path = p
                break
    task_path = None
    direct = input_dir / "task.md"
    if direct.is_file():
        task_path = direct
    else:
        for p in sorted(input_dir.glob("*.md")):
            if p.name.lower() == "task.md":
                task_path = p
                break
        if task_path is None:
            for p in sorted(input_dir.glob("*.md")):
                task_path = p
                break
    return case_path, task_path


def _prepare(input_dir, work_dir, output_dir, language="auto", labels_file=None, quiet=False) -> int:
    in_dir = Path(input_dir)
    if not in_dir.is_dir():
        _err("[prepare] input directory not found: %s" % in_dir)
        return 1
    work, out = Path(work_dir), Path(output_dir)
    work.mkdir(parents=True, exist_ok=True)
    out.mkdir(parents=True, exist_ok=True)
    case_path, task_path = _find_case_task(in_dir)
    case_obj = {}
    if case_path is not None:
        obj, err = _read_json_file(case_path)
        if err:
            if not quiet:
                _err("[prepare] case.json is not valid JSON: %s (continuing with task.md / labels override)" % err)
        elif not isinstance(obj, dict):
            if not quiet:
                _err("[prepare] case.json root is not a JSON object; ignored")
        else:
            case_obj = obj
    else:
        if not quiet:
            _err("[prepare] case.json not found under %s (continuing with task.md / labels override)" % in_dir)
    task_text = core.read_text(task_path) if task_path is not None else None
    files = core.inventory_files(in_dir)
    labels_override = None
    if labels_file:
        lp = Path(labels_file)
        if not lp.is_file():
            _err("[prepare] labels file not found: %s" % lp)
            return 1
        labels_override, err = _read_json_file(lp)
        if err:
            _err("[prepare] labels file is not valid JSON: %s" % err)
            return 1
    model = core.build_case_model(input_dir=in_dir, work_dir=work, output_dir=out, case_obj=case_obj,
                                  task_text=task_text or "", files=files, labels_override=labels_override,
                                  language_override=language or "auto")
    # write work products
    core.write_json(work / "case_digest.json", model)
    core.write_json(work / "labels.json", {
        "case_id": model["case_id"], "language_mode": model["language_mode"],
        "languages": model["languages"], "language_source": model["language_source"],
        "font": model["font"], "layout": model["layout"], "labels": model["labels"],
    })
    core.write_json(work / "generation_plan.json", {
        "case_id": model["case_id"], "language_mode": model["language_mode"],
        "languages": model["languages"], "jobs": model["jobs"],
    })
    prompts_dir = work / "prompts"
    prompts_dir.mkdir(parents=True, exist_ok=True)
    for old in prompts_dir.glob("*.md"):
        try:
            old.unlink()
        except OSError:
            pass
    for job in model["jobs"]:
        core.write_text(prompts_dir / (job["job_id"] + ".md"), core.build_prompt(model, job))
    core.write_text(work / "brief.md", core.build_brief(model))
    labels = model["labels"]
    n_unres = sum(1 for l in labels if l.get("status") == "unresolved")
    n_edit = sum(1 for l in labels if l.get("status") != "unresolved")
    _say("[prepare] case_id=%s mode=%s labels=%d editable=%d unresolved=%d"
         % (model["case_id"], model["language_mode"], len(labels), n_edit, n_unres), quiet)
    if model["figures"].get("primary"):
        p = model["figures"]["primary"]
        _say("[prepare] primary image: %s (%sx%s, %s)" % (p["rel"], p.get("width"), p.get("height"), p.get("format")), quiet)
    else:
        _say("[prepare] primary image: NOT FOUND", quiet)
    _say("[prepare] wrote: %s" % ", ".join(str(work / f) for f in
                                          ("brief.md", "labels.json", "case_digest.json", "generation_plan.json")
                                          + tuple("prompts/%s.md" % j["job_id"] for j in model["jobs"])), quiet)
    for w in model.get("warnings", [])[:6]:
        _say("[prepare] warning: " + w, quiet)
    if model["jobs"]:
        job = model["jobs"][0]
        _say("[prepare] next: call the image-edit model with %s and the input image, save to %s, then run finalize."
             % (job["prompt_file"], job["output_image"]), quiet)
    else:
        _say("[prepare] no editable label/job: read brief.md and follow the labels_override fallback in SKILL.md.", quiet)
    return 0


def _finalize(input_dir, work_dir, output_dir, image_overrides=None, contract_values_file=None, quiet=False) -> int:
    work, out = Path(work_dir), Path(output_dir)
    in_dir = Path(input_dir)
    digest_path = work / "case_digest.json"
    if not digest_path.is_file():
        _say("[finalize] no prepared plan found in %s; running prepare first" % work, quiet)
        code = _prepare(in_dir, work, out, "auto", None, quiet=True)
        if code != 0:
            return code
    model, err = _read_json_file(digest_path)
    if err or not isinstance(model, dict):
        _err("[finalize] cannot read %s: %s" % (digest_path, err))
        return 1
    out.mkdir(parents=True, exist_ok=True)
    labels = model.get("labels") or []
    jobs = model.get("jobs") or []
    mode = model.get("language_mode", "single")
    contract = model.get("contract") or {}

    # --image overrides
    override_map = {}
    raw_overrides = list(image_overrides or [])
    if len(jobs) == 1 and raw_overrides and all("=" not in x for x in raw_overrides):
        jid = jobs[0].get("job_id") or mode
        override_map[jid] = raw_overrides[0]
        raw_overrides = raw_overrides[1:]
    for item in raw_overrides:
        if "=" not in item:
            _err("[finalize] --image expects LANG=PATH, got: %s" % item)
            return 1
        k, v = item.split("=", 1)
        override_map[k.strip()] = v.strip()

    # contract value overrides
    contract_overrides = {}
    if contract_values_file:
        cp = Path(contract_values_file)
        if not cp.is_file():
            _err("[finalize] contract-values file not found: %s" % cp)
            return 1
        obj, err = _read_json_file(cp)
        if err or not isinstance(obj, dict):
            _err("[finalize] contract-values must be a JSON object: %s" % (err or "not an object"))
            return 1
        contract_overrides = obj

    # source figure
    primary = model.get("figures", {}).get("primary") or {}
    source_path = None
    if primary:
        for cand in (in_dir / str(primary.get("rel") or ""), Path(str(primary.get("path") or ""))):
            try:
                if str(cand) and cand.is_file():
                    source_path = cand.resolve()
                    break
            except OSError:
                continue
    source_info = core.image_info(source_path) if source_path is not None else {"exists": False}
    source_sha_changed = bool(primary and source_info.get("exists") and primary.get("sha256")
                              and source_info.get("sha256") != primary.get("sha256"))

    # label region boxes for the ROI diff (only when every label has a numeric bbox)
    roi_boxes = None
    if labels:
        boxes = []
        all_have = True
        for l in labels:
            bb = ((l.get("layout") or {}).get("constraints") or {}).get("bbox")
            if bb:
                boxes.append(bb)
            else:
                all_have = False
        if all_have and boxes:
            roi_boxes = boxes

    # ---------------- image validation
    images_meta = []
    used_override_keys = set()
    for job in jobs:
        jid = job.get("job_id") or job.get("language_mode") or mode
        out_name = job.get("output_filename") or os.path.basename(str(job.get("output_image") or "figure.png"))
        out_path = (out / out_name).resolve()
        src_key = next((k for k in (jid, job.get("language_mode"), mode) if k in override_map), None)
        if src_key is None and len(jobs) == 1 and len(override_map) == 1:
            # one job + one override: accept any single LANG= key as that job
            src_key = next(iter(override_map.keys()))
        if src_key is not None:
            used_override_keys.add(src_key)
        src_override = override_map.get(src_key) if src_key is not None else None
        imported_from = None
        override_missing = False
        if src_override:
            sp = Path(src_override)
            if sp.is_file():
                if sp.resolve() != out_path:
                    out_path.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(sp, out_path)
                imported_from = str(sp)
                ii = core.image_info(out_path)
            else:
                override_missing = True
                imported_from = str(sp)
                ii = {"exists": False, "format": None, "width": None, "height": None, "sha256": None, "size_bytes": None}
        else:
            ii = core.image_info(out_path)
        exists = bool(ii.get("exists"))
        diff = None
        if exists and source_path is not None:
            diff = core.image_diff(source_path, out_path, roi_boxes=roi_boxes)
        images_meta.append({
            "job_id": jid, "language": job.get("language_mode") or mode, "filename": out_name,
            "path": str(out_path), "exists": exists, "format": ii.get("format"),
            "width": ii.get("width"), "height": ii.get("height"), "sha256": ii.get("sha256"),
            "size_bytes": ii.get("size_bytes"), "source_sha256": source_info.get("sha256"),
            "source_rel": primary.get("rel"), "diff": diff, "imported_from": imported_from,
            "override_missing": override_missing, "language_label": job.get("language_label"),
        })
    unknown_overrides = [k for k in override_map if k not in used_override_keys]

    rows = core.build_label_rows(labels, mode, {m["job_id"]: m["filename"] for m in images_meta if m["exists"]})
    summary = core.summarize_label_rows(rows, labels)
    changes_obj = core.build_changes(model, rows, images_meta)

    # ---------------- limitations (honest runtime notes)
    limitations = list(model.get("warnings", []))
    for l in labels:
        if l.get("status") == "unresolved":
            reasons = "; ".join(str(it.get("message")) for it in l.get("issues", []) if it.get("severity") == "error")
            limitations.append("label %s is unresolved and was left unchanged: %s" % (l["id"], reasons or "missing target text"))
    if not jobs:
        limitations.append("no output image was generated because no editable label/job exists")
    for m in images_meta:
        if not m["exists"]:
            limitations.append("output image for job '%s' is missing at %s%s; the figure was not generated or was not saved there"
                               % (m["job_id"], m["path"], " (override path missing)" if m["override_missing"] else ""))
        elif source_info.get("sha256") and m.get("sha256") == source_info.get("sha256"):
            limitations.append("output image %s is byte-identical to the source image; no text edit is visible" % m["filename"])
    if source_sha_changed:
        limitations.append("source image hash differs from the hash recorded by prepare; the source may have changed since prepare")
    for m in images_meta:
        if (m["exists"] and m.get("width") and source_info.get("width")
                and (m["width"], m["height"]) != (source_info.get("width"), source_info.get("height"))):
            limitations.append("output image %s is %sx%s while the source is %sx%s; canvas size changed"
                               % (m["filename"], m["width"], m["height"], source_info.get("width"), source_info.get("height")))
    if images_meta and any(m["exists"] for m in images_meta) and not any((m.get("diff") or {}).get("available") for m in images_meta):
        reasons = sorted({(m.get("diff") or {}).get("reason") or "unavailable" for m in images_meta if m["exists"]})
        limitations.append("pixel diff unavailable (%s); non-target preservation was not measured" % "; ".join(reasons))
    if unknown_overrides:
        limitations.append("--image override(s) for unknown job(s) ignored: %s" % ", ".join(unknown_overrides))
    limitations.append("rendered text in the generated image(s) was not OCR-verified by this script; perform the visual checklist in SKILL.md (step 3)")
    limitations.append("line breaks, font scale and placement are deterministic estimates from character-width metrics, not measured render results")
    # optional manual visual-QA notes written by the evaluation agent:
    # lines starting with "LIMITATION:" go to limitations, the rest go to notes
    qa_path = work / "visual_qa.md"
    qa_lines = []
    if qa_path.is_file():
        qa_text = core.read_text(qa_path) or ""
        qa_lines = [ln.strip() for ln in qa_text.splitlines() if ln.strip()]
        for ln in qa_lines:
            if ln.lower().startswith("limitation:"):
                val = ln.split(":", 1)[1].strip()
                if val:
                    limitations.append(val)
    limitations = core.unique(limitations)

    notes = list(model.get("notes", []))
    notes.append("output image filename source: %s" % (jobs[0].get("output_source") if jobs else "n/a"))
    if contract.get("fields"):
        notes.append("output_contract fields: %s" % ", ".join(f["name"] for f in contract["fields"]))
    if qa_lines:
        note_lines = [ln for ln in qa_lines if not ln.lower().startswith("limitation:")]
        if note_lines:
            notes.append("visual_qa: " + " | ".join(note_lines)[:2000])
    notes = core.unique(notes)
    environment = core.environment_info()
    timestamp = core.now_utc()

    # ---------------- checks (part 1: parsing, rules, images)
    checks = []

    def add(cid, name, status, detail, metrics=None):
        item = {"id": cid, "name": name, "status": status, "detail": detail}
        if metrics is not None:
            item["metrics"] = metrics
        checks.append(item)

    if primary:
        add("P01", "primary figure found", "pass",
            "primary image: %s (%sx%s, %s)" % (primary.get("rel"), primary.get("width"), primary.get("height"), primary.get("format")))
    else:
        add("P01", "primary figure found", "warn", "no input image found; generated images cannot be compared with the source")
    if labels:
        add("P02", "labels parsed", "pass", "%d label(s) parsed from case.json/task.md/labels override" % len(labels))
    else:
        add("P02", "labels parsed", "fail", "no labels parsed; write labels_override.json and rerun prepare with --labels-file")
    if mode in ("zh", "en", "bilingual"):
        add("P03", "output language resolved", "pass", "mode=%s (source: %s)" % (mode, model.get("language_source")))
    elif mode == "single":
        add("P03", "output language resolved", "warn",
            "single-text mode: the language requirement was not explicit; only the case-given text is rendered and no extra language version is produced (source: %s)" % model.get("language_source"))
    else:
        add("P03", "output language resolved", "fail", "language mode could not be resolved")
    unresolved = [l["id"] for l in labels if l.get("status") == "unresolved"]
    if not labels:
        add("P04", "required target texts complete", "fail", "no labels")
    elif unresolved:
        add("P04", "required target texts complete", "fail",
            "unresolved labels (left unchanged, no translation invented): %s" % ", ".join(unresolved))
    else:
        add("P04", "required target texts complete", "pass", "%d label(s) have complete target text" % len(labels))
    lint_warn = sum(1 for l in labels for it in l.get("issues", []) if it.get("severity") == "warn")
    lint_err = sum(1 for l in labels for it in l.get("issues", []) if it.get("severity") == "error")
    if lint_err or lint_warn:
        add("L01", "text lint", "warn", "%d error issue(s) and %d warning issue(s); see label_check.json issues (case-given text is never rewritten)" % (lint_err, lint_warn))
    elif labels:
        add("L01", "text lint", "pass", "no error/warning lint issues (advisory lint never rewrites the case-given text)")
    else:
        add("L01", "text lint", "skipped", "no labels")
    overflow = [l["id"] for l in labels if (l.get("layout") or {}).get("fits") is False]
    collisions = [l["id"] for l in labels if ((l.get("layout") or {}).get("placement") or {}).get("collision")]
    if overflow or collisions:
        add("L02", "layout estimate within limits", "warn",
            "estimated overflow: %s; estimated collisions: %s" % (", ".join(overflow) or "none", ", ".join(collisions) or "none"))
    elif labels:
        add("L02", "layout estimate within limits", "pass", "all labels fit within the estimated line/width limits")
    else:
        add("L02", "layout estimate within limits", "skipped", "no labels")

    existing = [m for m in images_meta if m["exists"]]
    if not jobs:
        add("I01", "output images present", "fail", "no generation job exists (no editable labels)")
    elif not existing:
        add("I01", "output images present", "fail",
            "no output image found at the planned path(s): %s" % ", ".join(m["path"] for m in images_meta))
    elif len(existing) < len(images_meta):
        add("I01", "output images present", "fail",
            "missing output image(s) for job(s): %s" % ", ".join(m["job_id"] for m in images_meta if not m["exists"]))
    else:
        add("I01", "output images present", "pass", "output image(s): %s" % ", ".join(m["filename"] for m in existing))
    if not existing:
        add("I02", "output images readable", "skipped", "no output image to inspect")
    else:
        bad = [m["job_id"] for m in existing if m.get("format") in (None, "unknown")]
        no_dim = [m["job_id"] for m in existing if m.get("width") is None or m.get("height") is None]
        if bad:
            add("I02", "output images readable", "fail", "unrecognised image format for job(s): %s" % ", ".join(bad))
        elif no_dim:
            add("I02", "output images readable", "warn",
                "format recognised but pixel dimensions could not be parsed for job(s): %s" % ", ".join(no_dim))
        else:
            add("I02", "output images readable", "pass",
                "; ".join("%s: %s %sx%s" % (m["filename"], m["format"], m["width"], m["height"]) for m in existing))
    if source_path is None:
        add("I03", "output differs from source", "skipped", "no source image to compare")
    elif not existing:
        add("I03", "output differs from source", "fail", "no output image exists, so no edit can be shown")
    else:
        identical = [m["job_id"] for m in existing if m.get("sha256") and source_info.get("sha256") and m["sha256"] == source_info["sha256"]]
        if identical:
            add("I03", "output differs from source", "fail", "output image byte-identical to source: %s" % ", ".join(identical))
        else:
            add("I03", "output differs from source", "pass", "output image hash differs from the source image")
    if source_path is None or not existing:
        add("I04", "canvas size preserved", "skipped", "no output/source image pair")
    else:
        mism = [m for m in existing if m.get("width") and m.get("height") and source_info.get("width")
                and (m["width"], m["height"]) != (source_info.get("width"), source_info.get("height"))]
        if mism:
            add("I04", "canvas size preserved", "warn",
                "; ".join("%s is %sx%s vs source %sx%s" % (m["filename"], m["width"], m["height"], source_info.get("width"), source_info.get("height")) for m in mism))
        elif any(m.get("width") is None or m.get("height") is None for m in existing) or source_info.get("width") is None:
            add("I04", "canvas size preserved", "skipped", "dimensions unavailable")
        else:
            add("I04", "canvas size preserved", "pass", "all output images keep the source canvas size")
    diffs = [(m, m.get("diff")) for m in existing if (m.get("diff") or {}).get("available")]
    if diffs:
        add("I05", "pixel diff measured", "info",
            "observational only (threshold>%s per channel): %s" % (
                diffs[0][1].get("threshold"),
                "; ".join("%s material_changed_ratio=%.4f mean_abs_diff=%.3f method=%s"
                          % (m["filename"], d.get("material_changed_ratio") or 0.0, d.get("mean_abs_diff") or 0.0, d.get("method"))
                          for m, d in diffs)),
            metrics=[{"image": m["filename"], **d} for m, d in diffs])
    elif existing:
        add("I05", "pixel diff measured", "skipped", "pixel diff unavailable: %s" % "; ".join(sorted({(m.get("diff") or {}).get("reason") or "unavailable" for m in existing})))
    else:
        add("I05", "pixel diff measured", "skipped", "no output image")
    if existing and roi_boxes:
        rois = [(m["job_id"], (m.get("diff") or {}).get("roi") or {}) for m in existing]
        rois = [(j, r) for j, r in rois if r.get("available")]
        if rois:
            worst = max((r.get("outside_material_changed_ratio") or 0.0) for _, r in rois)
            status = "warn" if worst > 0.15 else "info"
            add("I06", "diff outside label regions", status,
                "ROI = the case-provided label boxes; outside material-changed ratio max=%.4f (observational, not a pass/fail gate)" % worst)
        else:
            add("I06", "diff outside label regions", "skipped", "no pixel diff available")
    else:
        add("I06", "diff outside label regions", "skipped", "not every label has a numeric bbox; ROI diff not computed")
    add("V01", "visual text verification", "manual_required",
        "this script has no OCR: read each generated image and verify every label character-by-character, the language version, line breaks, overlap and untouched graphics (SKILL.md step 3)")
    if qa_lines:
        n_lim = sum(1 for ln in qa_lines if ln.lower().startswith("limitation:"))
        add("V02", "visual QA notes merged", "info",
            "%d line(s) from work/visual_qa.md were merged (%d into limitations, %d into notes; manual QA, not automated)"
            % (len(qa_lines), n_lim, len(qa_lines) - n_lim))
    add("E01", "environment probe", "info",
        "python %s; pillow=%s; png decoder=%s; network_used=%s"
        % (environment.get("python"), environment.get("pillow"), environment.get("png_decoder"), environment.get("network_used")))

    # ---------------- write label_check + changes before contract file-pattern checks
    label_json = core.build_label_check_json(model, rows, summary, notes=notes)
    core.write_json(out / "label_check.json", label_json)
    core.write_text(out / "label_check.csv", core.render_label_check_csv(rows))
    core.write_text(out / "label_check.md", core.render_label_check_md(model, rows, summary, extra_notes=limitations))
    core.write_json(out / "changes.json", changes_obj)

    # ---------------- contract fill (pass 1) + contract checks
    artifacts = [m["filename"] for m in existing] + [
        "label_check.md", "label_check.json", "label_check.csv", "changes.json", "verify_report.json", "result.json"]

    def make_ctx(verify_obj, status_val):
        return {
            "case_id": model["case_id"], "status": status_val, "language_mode": mode,
            "languages": model.get("languages", []), "limitations": limitations, "notes": notes,
            "summary": "Figure label correction for case %s: language mode %s; %d label row(s); %d output image(s); status %s."
                       % (model["case_id"], mode, len(rows), len(existing), status_val),
            "title": "Figure label correction report — %s" % model["case_id"],
            "image_paths": [m["filename"] for m in existing],
            "images_by_language": {m["job_id"]: m["filename"] for m in existing},
            "label_rows": rows, "label_summary": summary,
            "label_check_md": "label_check.md", "label_check_json": "label_check.json", "label_check_csv": "label_check.csv",
            "changes_path": "changes.json", "changes_obj": changes_obj,
            "verify_report_path": "verify_report.json", "verify_report_obj": verify_obj,
            "prompt_paths": [j.get("prompt_file") for j in jobs],
            "artifacts": artifacts, "font": model.get("font", {}), "layout": model.get("layout", {}),
            "environment": environment, "timestamp": timestamp,
        }

    # provisional verify report for pass-1 contract fill
    provisional_verify = {"case_id": model["case_id"], "checks": checks,
                          "summary": core.summarize_checks(checks)}
    ctx1 = make_ctx(provisional_verify, "partial")
    values1, fill1, missing1 = core.fill_contract_fields(contract, ctx1, contract_overrides)

    fields = contract.get("fields", [])
    if not fields:
        add("C01", "output_contract fields filled", "warn",
            "no output_contract declared in case.json; case_id, status and artifacts are still written")
    elif missing1:
        add("C01", "output_contract fields filled", "fail", "missing/unfilled contract fields: %s" % ", ".join(missing1))
    else:
        untyped_null = [n for n, f in fill1.items() if str(f.get("source", "")).startswith("unrecognized")]
        if untyped_null:
            add("C01", "output_contract fields filled", "warn",
                "all typed fields filled; untyped unrecognised field(s) left null: %s" % ", ".join(untyped_null))
        else:
            add("C01", "output_contract fields filled", "pass", "%d contract field(s) filled" % len(fields))
    pat = core.contract_file_patterns_present(contract, out)
    if pat["checked"] == 0:
        add("C02", "contract file patterns present", "skipped", "no file path/pattern declared in output_contract")
    elif pat["missing"]:
        add("C02", "contract file patterns present", "fail", "missing declared output file(s): %s" % ", ".join(pat["missing"]))
    else:
        add("C02", "contract file patterns present", "pass", "declared output file(s) present: %s" % ", ".join(pat["present"]))
    rb_ok = bool(labels) and all(l["id"] in (changes_obj.get("rollback", {}).get("original_texts") or {}) for l in labels)
    add("C03", "changes/rollback manifest", "pass" if rb_ok else "fail",
        "changes.json records every label's original text, target, basis and rollback instructions" if rb_ok
        else "rollback manifest does not cover every label")

    failed = any(c["status"] == "fail" for c in checks) or bool(missing1)
    status = "partial" if (failed or not jobs or not labels) else "complete"

    # ---------------- final verify report + contract values + result.json
    verify_report = {
        "case_id": model["case_id"],
        "generated_at": timestamp,
        "result_status": status,
        "checks": checks,
        "summary": core.summarize_checks(checks),
        "images": images_meta,
        "source_figure": {"rel": primary.get("rel"), "path": str(source_path) if source_path else None,
                          "sha256": source_info.get("sha256"), "width": source_info.get("width"),
                          "height": source_info.get("height")},
        "labels": {"total": len(labels), "unresolved": [l["id"] for l in labels if l.get("status") == "unresolved"],
                   "overflow": overflow, "collisions": collisions},
        "environment": environment,
        "text_verification": {
            "automated_ocr": False, "manual_required": True,
            "note": "No OCR is performed. Verify each generated image visually against label_check.md (SKILL.md step 3).",
        },
        "notes": notes,
        "limitations": limitations,
    }
    ctx2 = make_ctx(verify_report, status)
    values2, fill2, missing2 = core.fill_contract_fields(contract, ctx2, contract_overrides)
    if missing2 and not missing1:
        status = "partial"
        verify_report["result_status"] = status
    core.write_json(out / "verify_report.json", verify_report)
    result = core.assemble_result(
        model=model, status=status, rows=rows, summary=summary, images=images_meta,
        verify_report=verify_report, limitations=limitations, notes=notes,
        contract_values=values2, contract_fill=fill2, contract_missing=missing2,
        environment=environment, artifacts=artifacts, timestamp=timestamp)
    core.write_json(out / "result.json", result)

    expected_files = ["label_check.md", "label_check.json", "label_check.csv", "changes.json",
                      "verify_report.json", "result.json"] + [m["filename"] for m in existing]
    missing_files = [f for f in expected_files if not (out / f).is_file()]
    _say("[finalize] case_id=%s mode=%s rows=%d images=%d status=%s"
         % (model["case_id"], mode, len(rows), len(existing), status), quiet)
    if jobs:
        for m in images_meta:
            _say("[finalize] image %s: %s" % (m["filename"], "OK %s %sx%s" % (m["format"], m["width"], m["height"]) if m["exists"] else "MISSING"), quiet)
    _say("[finalize] checks: %s" % ", ".join("%s=%s" % (k, v) for k, v in core.summarize_checks(checks).items() if k != "failed_ids"), quiet)
    if missing_files:
        _err("[finalize] expected output file(s) missing: %s" % ", ".join(missing_files))
    _say("[finalize] wrote: %s" % ", ".join(str(out / f) for f in expected_files if (out / f).is_file()), quiet)
    if status != "complete":
        _say("[finalize] result.json lists the limitations and failing checks; fix them and rerun finalize if possible.", quiet)
    return 0 if status == "complete" else 2


def _self_test_skill() -> int:
    checks = []

    def ok(name, cond):
        checks.append((name, bool(cond)))

    with tempfile.TemporaryDirectory() as td:
        td = Path(td)

        def make_case(name, contract=True, extra_label=False, bilingual=False):
            in_dir = td / name / "input"
            in_dir.mkdir(parents=True, exist_ok=True)
            labels = [
                {"id": "L1", "original": "Temprature (°C)", "correct": "Temperature (°C)",
                 "position": "y-axis title", "basis": "spelling error"},
                {"id": "L2", "original": "Yield (%)", "en": "Yield (%)", "position": "x-axis label"},
            ]
            if bilingual:
                labels = [
                    {"id": "L1", "original": "温度", "zh": "温度", "en": "Temperature", "position": "y-axis title", "basis": "bilingual table"},
                    {"id": "L2", "original": "Yield (%)", "zh": "产率", "en": "Yield (%)", "position": "x-axis label"},
                ]
            if extra_label:
                labels.append({"id": "L3", "original": "Pressure (kPa)", "en": "Pressure (kPa)", "position": "panel b"})
            case = {"case_id": "selftest-" + name, "language": "bilingual" if bilingual else "en",
                    "labels": labels, "font": {"family": "Arial", "size": 14}}
            if contract:
                case["output_contract"] = {
                    "updated_images": {"type": "array"},
                    "label_check": {"type": "string"},
                    "changes_path": {"type": "string"},
                    "status": {"type": "string"},
                    "uncertainty": {"type": "array"},
                }
            core.write_json(in_dir / "case.json", case)
            core.write_text(in_dir / "task.md", "# Task\n输出语言：%s\n\n| 原文 | 英文 | 位置 |\n|---|---|---|\n| Temprature (°C) | Temperature (°C) | y-axis |\n"
                            % ("中英双语" if bilingual else "英文"))
            core.make_test_png(in_dir / "figure.png", 120, 80, base=(255, 255, 255), patch=(0, 0, 120, 4, (0, 0, 0)))
            return in_dir

        # --- normal flow
        in1 = make_case("case1")
        work1, out1 = td / "case1" / "work", td / "case1" / "out"
        code = _prepare(in1, work1, out1, "en", None, quiet=True)
        ok("prepare exit 0", code == 0)
        ok("prepare wrote files", all((work1 / f).is_file() for f in
                                      ("case_digest.json", "labels.json", "generation_plan.json", "brief.md", "prompts/en.md")))
        plan = json.loads((work1 / "generation_plan.json").read_text(encoding="utf-8"))
        ok("prepare generated one job", len(plan["jobs"]) == 1)
        job = plan["jobs"][0]
        ok("job output path default", job["output_filename"] == "figure_en.png")
        out_png = Path(job["output_image"])
        core.make_test_png(out_png, 120, 80, base=(255, 255, 255), patch=(10, 40, 60, 52, (20, 20, 20)))
        code = _finalize(in1, work1, out1, None, None, quiet=True)
        ok("finalize exit 0", code == 0)
        res = json.loads((out1 / "result.json").read_text(encoding="utf-8"))
        ok("result complete", res.get("status") == "complete")
        ok("result case_id", res.get("case_id") == "selftest-case1")
        ok("result contract fields", res.get("updated_images") == ["figure_en.png"] and res.get("label_check") == "label_check.md")
        ok("result output files exist", all((out1 / f).is_file() for f in
                                            ("label_check.md", "label_check.json", "label_check.csv", "changes.json", "verify_report.json", "result.json")))
        lc = json.loads((out1 / "label_check.json").read_text(encoding="utf-8"))
        ok("label rows", len(lc["items"]) == 2 and lc["items"][0]["corrected"] == "Temperature (°C)")
        ok("label basis preserved", lc["items"][0]["basis"] == "spelling error" and
           lc["items"][1]["basis"].startswith("输入给定文字"))
        ch = json.loads((out1 / "changes.json").read_text(encoding="utf-8"))
        ok("changes rollback originals", ch["rollback"]["original_texts"]["L1"] == "Temprature (°C)")
        ok("changes has generated_in", ch["changes"][0]["generated_in"] == "figure_en.png")
        vr = json.loads((out1 / "verify_report.json").read_text(encoding="utf-8"))
        ok("verify V01 manual_required", any(c["id"] == "V01" and c["status"] == "manual_required" for c in vr["checks"]))
        ok("verify diff measured", any(c["id"] == "I05" and c["status"] == "info" for c in vr["checks"]))
        ok("verify text_verification flag", vr["text_verification"]["automated_ocr"] is False)
        # --- optional manual visual-QA notes: LIMITATION: -> limitations, rest -> notes
        (work1 / "visual_qa.md").write_text(
            "LIMITATION: manual check: L2 line spacing tight\nTried 2 retries; label L2 still slightly tight\n",
            encoding="utf-8")
        code = _finalize(in1, work1, out1, None, None, quiet=True)
        resv = json.loads((out1 / "result.json").read_text(encoding="utf-8"))
        vrv = json.loads((out1 / "verify_report.json").read_text(encoding="utf-8"))
        ok("visual_qa limitation merged", any("L2 line spacing tight" in x for x in resv.get("limitations", [])))
        ok("visual_qa note merged", any("visual_qa:" in x for x in resv.get("notes", [])))
        ok("visual_qa V02 info", any(c["id"] == "V02" and c["status"] == "info" for c in vrv["checks"]))
        ok("visual_qa does not block complete", code == 0 and resv.get("status") == "complete")

        # --- missing image -> partial, exit 2
        in2 = make_case("case2")
        work2, out2 = td / "case2" / "work", td / "case2" / "out"
        _prepare(in2, work2, out2, "en", None, quiet=True)
        code = _finalize(in2, work2, out2, None, None, quiet=True)
        res2 = json.loads((out2 / "result.json").read_text(encoding="utf-8"))
        ok("missing image exit 2", code == 2)
        ok("missing image partial", res2.get("status") == "partial")
        ok("missing image limitation", any("missing" in x.lower() for x in res2.get("limitations", [])))
        ok("missing image no contract image filled", res2.get("updated_images") == [])

        # --- --image override copies into the output path
        alt = td / "alt.png"
        core.make_test_png(alt, 120, 80, patch=(5, 5, 20, 20, (10, 20, 30)))
        code = _finalize(in2, work2, out2, ["en=%s" % alt], None, quiet=True)
        res3 = json.loads((out2 / "result.json").read_text(encoding="utf-8"))
        ok("image override complete", code == 0 and res3.get("status") == "complete" and (out2 / "figure_en.png").is_file())
        ok("image override imported", res3.get("updated_images") == ["figure_en.png"])

        # --- --contract-values override
        cv = td / "cv.json"
        core.write_json(cv, {"label_check": "custom_check.md", "reviewer": "ok"})
        code = _finalize(in2, work2, out2, None, str(cv), quiet=True)
        res4 = json.loads((out2 / "result.json").read_text(encoding="utf-8"))
        ok("contract-values override", res4.get("label_check") == "custom_check.md" and res4.get("reviewer") == "ok")

        # --- labels-file merge
        in3 = make_case("case3")
        work3, out3 = td / "case3" / "work", td / "case3" / "out"
        lf = td / "override.json"
        core.write_json(lf, {"labels": [{"id": "L3", "original": "Pressure (kPa)", "en": "Pressure (kPa)", "position": "panel b"}]})
        code = _prepare(in3, work3, out3, "en", str(lf), quiet=True)
        lab3 = json.loads((work3 / "labels.json").read_text(encoding="utf-8"))
        ok("labels-file merges new label", code == 0 and len(lab3["labels"]) == 3 and lab3["labels"][2]["id"] == "L3")
        ok("labels-file label editable", lab3["labels"][2]["status"] != "unresolved")

        # --- bilingual flow
        in4 = make_case("case4", bilingual=True)
        work4, out4 = td / "case4" / "work", td / "case4" / "out"
        code = _prepare(in4, work4, out4, "auto", None, quiet=True)
        plan4 = json.loads((work4 / "generation_plan.json").read_text(encoding="utf-8"))
        ok("bilingual mode", plan4["language_mode"] == "bilingual")
        core.make_test_png(Path(plan4["jobs"][0]["output_image"]), 120, 80, patch=(10, 10, 30, 30, (0, 0, 0)))
        prompt4 = core.read_text(work4 / "prompts" / "bilingual.md") or ""
        ok("bilingual prompt has both texts", '"温度"' in prompt4 and '"Temperature"' in prompt4 and "Bilingual" in prompt4)
        code = _finalize(in4, work4, out4, None, None, quiet=True)
        res4b = json.loads((out4 / "result.json").read_text(encoding="utf-8"))
        lc4 = json.loads((out4 / "label_check.json").read_text(encoding="utf-8"))
        ok("bilingual complete", code == 0 and res4b.get("status") == "complete")
        ok("bilingual rows per language", len(lc4["items"]) == 4 and {r["language"] for r in lc4["items"]} == {"zh", "en"})

        # --- anomaly: bilingual label missing the English side -> unresolved, partial
        in5 = td / "case5" / "input"
        in5.mkdir(parents=True, exist_ok=True)
        core.write_json(in5 / "case.json", {
            "case_id": "selftest-anomaly", "language": "bilingual",
            "labels": [{"id": "L1", "original": "X", "zh": "温度"},
                       {"id": "L2", "original": "Y", "zh": "压力", "en": "Pressure"}],
            "output_contract": {"label_check": {"type": "string"}, "status": {"type": "string"}},
        })
        core.write_text(in5 / "task.md", "# Task\n输出语言：中英双语\n")
        core.make_test_png(in5 / "figure.png", 80, 60)
        work5, out5 = td / "case5" / "work", td / "case5" / "out"
        code = _prepare(in5, work5, out5, "auto", None, quiet=True)
        plan5 = json.loads((work5 / "generation_plan.json").read_text(encoding="utf-8"))
        ok("anomaly prepare ok", code == 0 and plan5["jobs"][0]["unresolved_label_ids"] == ["L1"])
        prompt5 = core.read_text(work5 / "prompts" / "bilingual.md") or ""
        ok("anomaly prompt excludes unresolved target", "Unresolved input labels" in prompt5)
        core.make_test_png(Path(plan5["jobs"][0]["output_image"]), 80, 60, patch=(1, 1, 8, 8, (1, 2, 3)))
        code = _finalize(in5, work5, out5, None, None, quiet=True)
        res5 = json.loads((out5 / "result.json").read_text(encoding="utf-8"))
        lc5 = json.loads((out5 / "label_check.json").read_text(encoding="utf-8"))
        ok("anomaly partial exit 2", code == 2 and res5.get("status") == "partial")
        ok("anomaly unresolved row kept", any(it["id"] == "L1" and it["language"] == "en" and it["corrected"] is None for it in lc5["items"]))
        ok("anomaly no invented translation", all("Temperature" not in json.dumps(it, ensure_ascii=False) for it in lc5["items"] if it["id"] == "L1"))

        # --- no case.json but labels override + task.md language
        in6 = td / "case6" / "input"
        in6.mkdir(parents=True, exist_ok=True)
        core.make_test_png(in6 / "figure.png", 60, 40)
        core.write_text(in6 / "task.md", "# Task\n请输出英文版。\n")
        lf6 = td / "override6.json"
        core.write_json(lf6, {"labels": [{"id": "L1", "original": "A", "en": "B", "position": "top"}]})
        work6, out6 = td / "case6" / "work", td / "case6" / "out"
        code = _prepare(in6, work6, out6, "auto", str(lf6), quiet=True)
        m6 = json.loads((work6 / "case_digest.json").read_text(encoding="utf-8"))
        ok("no case.json fallback", code == 0 and m6["language_mode"] == "en" and len(m6["labels"]) == 1)

    passed = sum(1 for _, c in checks if c)
    for name, c in checks:
        if not c:
            print("SELFTEST FAIL: %s" % name)
    print("SELF-TEST %s g2_skill %s (%d/%d checks passed)" % ("OK" if passed == len(checks) else "FAILED", core.VERSION, passed, len(checks)))
    return 0 if passed == len(checks) else 1


def build_parser():
    ap = argparse.ArgumentParser(
        prog="g2_skill.py",
        description="G2 scientific-figure label correction and Chinese/English bilingual typesetting: "
                    "prepare parses the case and writes prompts; finalize validates images and writes result.json.")
    ap.add_argument("--version", action="store_true", help="print the skill version and exit")
    ap.add_argument("--self-test", action="store_true", help="run the built-in self-test (temporary files only) and exit")
    sub = ap.add_subparsers(dest="command", metavar="{prepare,finalize}")

    pp = sub.add_parser("prepare", help="parse the case and write brief.md, labels.json, generation_plan.json and prompts/*.md")
    pp.add_argument("--input", default="/input", help="input directory with case.json, task.md and the source image (default: /input)")
    pp.add_argument("--work", default="/app/work/g2", help="work directory for the label ledger, plan and prompts (default: /app/work/g2)")
    pp.add_argument("--output", default="/app/output", help="output directory where generated images will be saved (default: /app/output)")
    pp.add_argument("--language", default="auto", choices=["auto", "zh", "en", "bilingual", "single"],
                    help="override the output language mode when auto-detection is wrong (default: auto)")
    pp.add_argument("--labels-file", default=None, help="JSON file with labels you read from task.md or the image, merged over the parsed labels")

    fp = sub.add_parser("finalize", help="validate generated images and write label_check.*, changes.json, verify_report.json and result.json")
    fp.add_argument("--input", default="/input", help="input directory (default: /input)")
    fp.add_argument("--work", default="/app/work/g2", help="work directory produced by prepare (default: /app/work/g2)")
    fp.add_argument("--output", default="/app/output", help="output directory with the generated images (default: /app/output)")
    fp.add_argument("--image", action="append", default=[], metavar="LANG=PATH",
                    help="override a generated image path, e.g. en=/app/work/out.png (repeatable; a plain path is accepted when there is one job)")
    fp.add_argument("--contract-values", default=None, help="JSON object with extra/override top-level result.json fields (for special output_contract semantics)")
    return ap


def main(argv=None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    ap = build_parser()
    args = ap.parse_args(argv)
    if args.version:
        print("%s %s" % (core.SKILL_NAME, core.VERSION))
        return 0
    if args.self_test:
        return _self_test_skill()
    if not getattr(args, "command", None):
        ap.print_help()
        return 0
    try:
        if args.command == "prepare":
            return _prepare(args.input, args.work, args.output, args.language, args.labels_file)
        if args.command == "finalize":
            return _finalize(args.input, args.work, args.output, args.image, args.contract_values)
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        return 1
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
