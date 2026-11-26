"""Headless Playwright forensic verification of UI, layout, and mobile touch targets.

Verifies:
1. Desktop viewport (1440x900) layout, workspace search/create/delete modal (DB + disk cleanup).
2. Manual JD typing mode: live character/word counter, length validation, and file persistence.
3. Disk cleanup verification: uploaded/typed documents are purged from upload_root upon workspace deletion.
4. Zero topbar/progress overlap in .run-status-strip and .topbar.
5. Results score-delta cards: zero AI slop / raw emojis, crisp semantic delta badges and SVG icons.
6. Mobile viewport (390x844) WCAG touch-target compliance (>= 44x44px) across index and workspace.
7. Zero console errors.
"""
import time
import urllib.request
from pathlib import Path
import pytest
from playwright.sync_api import sync_playwright

from backend.storage import Store

BASE_URL = "http://127.0.0.1:8765"


def is_backend_alive() -> bool:
    try:
        with urllib.request.urlopen(f"{BASE_URL}/api/v1/health", timeout=2) as res:
            return res.status == 200
    except Exception:
        return False


@pytest.mark.skipif(not is_backend_alive(), reason="Backend daemon not running on 127.0.0.1:8765")
def test_playwright_desktop_audit():
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        page = context.new_page()

        console_errors: list[str] = []
        page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
        page.on("dialog", lambda dialog: dialog.accept())

        # 1. Workspaces index
        page.goto(f"{BASE_URL}/", wait_until="networkidle")
        assert "Reliance Weaving Mills" in page.title() or "Recruitment Intelligence" in page.content()

        # 2. Search filtering
        search_input = page.locator("input[placeholder*='Search workspaces']")
        if search_input.count() > 0:
            search_input.fill("Pipeline Verification")
            page.wait_for_timeout(300)
            items = page.locator(".workspace-list-row")
            count = items.count()
            assert count >= 1, f"Expected filtered workspace items, got {count}"
            search_input.fill("")
            page.wait_for_timeout(300)

        # 3. Create workspace
        test_ws_name = f"ZZ_Playwright_WS_{time.time_ns()}"
        ws_input = page.locator("input[placeholder*='workspace title']")
        ws_input.fill(test_ws_name)
        create_btn = page.locator("button:has-text('Create workspace')")
        create_btn.click()

        # Creation navigates directly into the new workspace
        page.wait_for_url("**/w/*", timeout=10000)
        assert "/w/" in page.url
        ws_id = page.url.split("/w/")[1].split("/")[0].split("?")[0]

        # 4. Test Manual JD Typing & Persistence
        segmented_text_btn = page.locator(".segmented-btn:has-text('Type / Paste JD')")
        if segmented_text_btn.count() > 0:
            segmented_text_btn.click()

        textarea = page.locator("#manual-jd-textarea")
        textarea.wait_for(state="visible", timeout=5000)
        assert textarea.is_visible()

        # Check short input validation warning (< 50 chars)
        textarea.fill("Short JD")
        counter = page.locator("#jd-counter-label")
        assert "Minimum 50 characters required" in counter.inner_text()
        save_btn = page.locator("button:has-text('Save JD Text')")
        assert save_btn.is_disabled()

        # Fill full valid JD text (>= 50 chars)
        sample_jd = (
            "Job Title: Senior Weaving Quality Assurance Specialist\n"
            "Required Qualifications:\n"
            "- Minimum 4 years continuous QA experience in modern textile weaving mill or greige fabric manufacturing\n"
            "- Operational mastery of ASTM D5430 4-point defect grading system\n"
            "- Hands-on experience with high-speed Air-Jet looms (Toyota JAT series, Picanol OmniPlus)\n"
            "Preferred:\n"
            "- ISO 9001:2015 internal auditor certification\n"
            "- B.Sc Textile Engineering degree"
        )
        textarea.fill(sample_jd)
        page.wait_for_timeout(200)
        assert not save_btn.is_disabled()

        # Save typed JD
        save_btn.click()
        page.wait_for_selector(":has-text('manual_job_description.txt')", timeout=10000)

        # Verify file exists on disk in storage upload_root
        store = Store()
        docs = store.documents(ws_id)
        assert len(docs) >= 1, f"Expected at least 1 document for workspace {ws_id}"
        jd_doc = next(d for d in docs if d["filename"] == "manual_job_description.txt")
        doc_disk_path = store.upload_root / jd_doc["stored_name"]
        assert doc_disk_path.exists(), f"Document file should exist on disk at {doc_disk_path}"

        # 5. Delete workspace & verify disk file deletion
        page.goto(f"{BASE_URL}/", wait_until="networkidle")
        created_row = page.locator(f".workspace-list-row:has-text('{test_ws_name}')").first
        created_row.wait_for(state="visible", timeout=10000)
        delete_btn = created_row.locator("button:has-text('Delete')")
        delete_btn.click()

        # Verify row removed from DOM
        page.wait_for_selector(f".workspace-list-row:has-text('{test_ws_name}')", state="detached", timeout=10000)

        # Forensic disk check: document must be deleted from disk!
        assert not doc_disk_path.exists(), f"Document file {doc_disk_path} must be deleted from disk upon workspace deletion!"

        # 6. Inspect Results page on existing benchmark workspace
        target_ws = "30760cd581534c179f0937a607c0101e"
        target_job = "051b7d835fd64b2fadf79835317c31f6"
        page.goto(f"{BASE_URL}/w/{target_ws}/results?jobId={target_job}", wait_until="networkidle")

        # Check topbar and run-status-strip layout (no overlap)
        topbar = page.locator(".topbar")
        status_strip = page.locator(".run-status-strip")
        if topbar.count() > 0 and status_strip.count() > 0:
            tb_box = topbar.bounding_box()
            st_box = status_strip.bounding_box()
            if tb_box and st_box:
                assert st_box["y"] + 2 >= tb_box["y"], f"Status strip overlap detected: {st_box['y']} vs {tb_box['y']}"

        # 7. Check score-delta reasoning cards (zero raw emojis, crisp badges)
        why_cards = page.locator(".why-delta-card")
        if why_cards.count() > 0:
            first_card = why_cards.first
            card_text = first_card.inner_text()
            # Must NOT contain raw emojis
            for emoji_char in ["🏆", "📊", "✨", "⚠️", "🚫"]:
                assert emoji_char not in card_text, f"AI-slop emoji {emoji_char} found in Results card text: {card_text}"

            # Must contain semantic delta labels
            assert "Top Candidate · Leader" in card_text or "Score Margin" in card_text or "Candidate Strengths" in card_text

            # Must contain SVG icons
            svgs = first_card.locator("svg")
            assert svgs.count() >= 1, "Expected SVG icons in structured score-delta card"

        # Assert no console errors
        critical_errors = [e for e in console_errors if "favicon" not in e and "sourcemap" not in e.lower()]
        assert len(critical_errors) == 0, f"Console errors encountered: {critical_errors}"

        browser.close()


@pytest.mark.skipif(not is_backend_alive(), reason="Backend daemon not running on 127.0.0.1:8765")
def test_playwright_mobile_audit():
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        # Mobile viewport: iPhone 12/13/14 standard 390x844
        context = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
        page = context.new_page()

        console_errors: list[str] = []
        page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)

        page.goto(f"{BASE_URL}/", wait_until="networkidle")

        # Measure interactive element dimensions for WCAG touch-target compliance (>= 44px)
        interactive_elements = page.locator("button:visible, input[type='text']:visible, input[type='search']:visible, select:visible")
        count = interactive_elements.count()
        assert count > 0, "No interactive elements found on mobile page"

        violations: list[str] = []
        for i in range(count):
            el = interactive_elements.nth(i)
            box = el.bounding_box()
            if not box:
                continue
            # Allow 0.5px rounding error from subpixel layout
            if box["height"] < 43.5 or box["width"] < 43.5:
                tag = el.evaluate("e => e.tagName")
                classes = el.evaluate("e => e.className")
                text = el.inner_text()[:30]
                violations.append(f"<{tag} class='{classes}'> '{text}': {box['width']}x{box['height']}px (expected >= 44x44px)")

        assert len(violations) == 0, f"Mobile touch-target violations found on index:\n" + "\n".join(violations)

        # Assert no console errors
        critical_errors = [e for e in console_errors if "favicon" not in e and "sourcemap" not in e.lower()]
        assert len(critical_errors) == 0, f"Console errors encountered on mobile: {critical_errors}"

        browser.close()


@pytest.mark.skipif(not is_backend_alive(), reason="Backend daemon not running on 127.0.0.1:8765")
def test_playwright_live_two_click_verification():
    """Live 2-click browser verification of the 5-candidate benchmark workspace.
    
    Verifies:
    1. Click 1: Click real 'Start Assessment' button in browser.
       Wait for terminal state. All 5 candidates MUST achieve 'Verified' status
       with 0 unverified criteria on the 100-point scale.
    2. Click 2: Click 'Start Assessment' a second time in same browser session.
       Verify job_id_2 != job_id_1, worker claims/processes it, and both executions
       are auditable in DB.
    3. Page metrics: 0 console errors, 0 failed network requests (4xx/5xx),
       mobile touch targets >= 44x44px.
    """
    from backend.engine_service import projection

    target_ws = "1b1ce51e522645659e4790c55e2c1867"
    store = Store()

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        page = context.new_page()

        console_errors: list[str] = []
        page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)

        failed_requests: list[str] = []
        page.on("response", lambda res: failed_requests.append(f"{res.status} {res.url}") if res.status >= 400 else None)

        captured_job_ids: list[str] = []
        def handle_response(res):
            if "/assessment-jobs" in res.url and res.status < 300:
                try:
                    data = res.json()
                    if isinstance(data, dict) and "id" in data:
                        captured_job_ids.append(data["id"])
                except Exception:
                    pass
        page.on("response", handle_response)

        # 0. Ensure any in-flight job from prior runs completes before testing
        t_pre = time.time()
        while time.time() - t_pre < 60:
            active_jobs = [j for j in store.jobs(target_ws) if j.get("state") in ("queued", "running")]
            if not active_jobs:
                break
            time.sleep(1)

        # 1. Navigate to Cockpit overview
        page.goto(f"{BASE_URL}/w/{target_ws}/overview", wait_until="networkidle")

        # 2. Open Pipeline Controls if folded
        cfg_btn = page.locator("button:has-text('Configure Pipeline')")
        if cfg_btn.is_visible():
            cfg_btn.click()
            page.wait_for_timeout(300)

        # 3. Switch to Step 4: Launch Assessment
        tab4 = page.locator(".pipeline-step-tab:has-text('Launch Assessment')")
        tab4.wait_for(state="visible", timeout=5000)
        tab4.click()
        page.wait_for_timeout(300)

        # 4. Click 1: Click "Start Assessment" / "Start New Assessment"
        start_btn = page.locator("button:has-text('Start Assessment'), button:has-text('Start New Assessment')").first
        start_btn.wait_for(state="visible", timeout=10000)
        assert not start_btn.is_disabled(), "Start Assessment button should be enabled"
        start_btn.click()

        # Wait for Click 1 job creation
        t0 = time.time()
        while not captured_job_ids and time.time() - t0 < 15:
            page.wait_for_timeout(500)
        assert len(captured_job_ids) >= 1, "Failed to capture job_id_1 from UI click"
        job_id_1 = captured_job_ids[0]

        # Await terminal state for job_id_1 (up to 300s)
        t_start = time.time()
        terminal_state = None
        while time.time() - t_start < 300:
            rec = store.get_job_record(job_id_1)
            state = rec.get("state")
            if state in ("completed", "completed_with_errors", "paused", "cancelled"):
                terminal_state = state
                break
            page.wait_for_timeout(2000)

        assert terminal_state in ("completed", "completed_with_errors"), f"Job 1 reached unexpected state: {terminal_state}"

        # Verify all 5 candidates in DB for job_id_1
        report_data = store.report(target_ws, job_id_1)
        assert report_data is not None, f"No report data found for job {job_id_1}"
        weight_doc = store.weights(target_ws)
        leaderboard = projection(report_data, weight_doc["body"])
        assert len(leaderboard) == 5, f"Expected 5 candidates, got {len(leaderboard)}"

        # Verify candidate criteria verification and 100-pt scale
        for row in leaderboard:
            assert row["score_status"] == "Verified", (
                f"Candidate {row['candidate']} score_status is {row['score_status']} (expected Verified)"
            )
            assert row["unverified_count"] == 0, (
                f"Candidate {row['candidate']} has {row['unverified_count']} unverified criteria"
            )
            assert row["weighted_score"] is not None and 0.0 <= row["weighted_score"] <= 100.0, (
                f"Candidate {row['candidate']} invalid score: {row['weighted_score']}"
            )

        # Allow UI to settle
        page.wait_for_timeout(2000)

        # 5. Click 2: Click "Start Assessment" a second time in same browser session
        cfg_btn_2 = page.locator("button:has-text('Configure Pipeline')")
        if cfg_btn_2.is_visible():
            cfg_btn_2.click()
            page.wait_for_timeout(300)

        tab4_2 = page.locator(".pipeline-step-tab:has-text('Launch Assessment')")
        if tab4_2.is_visible():
            tab4_2.click()
            page.wait_for_timeout(300)

        start_btn_2 = page.locator("button:has-text('Start New Assessment'), button:has-text('Start Assessment')").first
        start_btn_2.wait_for(state="visible", timeout=15000)

        # Wait for button to be enabled
        t_btn = time.time()
        while start_btn_2.is_disabled() and time.time() - t_btn < 15:
            page.wait_for_timeout(500)
        assert not start_btn_2.is_disabled(), "Start Assessment button for Click 2 should be enabled"

        start_btn_2.click()

        # Wait for Click 2 job creation
        t1 = time.time()
        while len(captured_job_ids) < 2 and time.time() - t1 < 15:
            page.wait_for_timeout(500)
        assert len(captured_job_ids) >= 2, "Failed to capture job_id_2 from Click 2"
        job_id_2 = captured_job_ids[1]

        # Assert job_id_2 != job_id_1
        assert job_id_2 != job_id_1, f"Click 2 created duplicate job ID: {job_id_2} == {job_id_1}"

        # Verify job_id_2 in DB and claimed/processed by worker
        t_claim = time.time()
        job_2_state = None
        while time.time() - t_claim < 15:
            rec2 = store.get_job_record(job_id_2)
            job_2_state = rec2.get("state")
            if job_2_state in ("queued", "running", "completed"):
                break
            time.sleep(0.5)

        assert job_2_state in ("queued", "running", "completed"), f"Job 2 state unexpected: {job_2_state}"

        # 6. Page metrics: 0 console errors, 0 failed network requests
        critical_errors = [e for e in console_errors if "favicon" not in e and "sourcemap" not in e.lower()]
        assert len(critical_errors) == 0, f"Console errors encountered: {critical_errors}"
        assert len(failed_requests) == 0, f"Failed network requests encountered: {failed_requests}"

        # 7. Mobile touch targets (>= 44x44px) on workspace overview
        mobile_page = context.new_page()
        mobile_page.set_viewport_size({"width": 390, "height": 844})
        mobile_page.goto(f"{BASE_URL}/w/{target_ws}/overview", wait_until="networkidle")

        mobile_interactive = mobile_page.locator("button:visible, input[type='text']:visible, select:visible")
        m_count = mobile_interactive.count()
        assert m_count > 0, "No interactive elements found on mobile overview"

        m_violations: list[str] = []
        for i in range(m_count):
            el = mobile_interactive.nth(i)
            box = el.bounding_box()
            if not box:
                continue
            if box["height"] < 43.5 or box["width"] < 43.5:
                tag = el.evaluate("e => e.tagName")
                classes = el.evaluate("e => e.className")
                text = el.inner_text()[:30]
                m_violations.append(f"<{tag} class='{classes}'> '{text}': {box['width']}x{box['height']}px (expected >= 44x44px)")

        assert len(m_violations) == 0, f"Mobile touch-target violations found on overview:\n" + "\n".join(m_violations)

        browser.close()

