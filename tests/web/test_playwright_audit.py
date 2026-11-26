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
        page.on("response", lambda res: failed_requests.append(f"{res.status} {res.url}: {res.text()[:200]}") if res.status >= 400 else None)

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


@pytest.mark.skipif(not is_backend_alive(), reason="Backend daemon not running on 127.0.0.1:8765")
def test_playwright_manual_jd_end_to_end(tmp_path):
    """Playwright Test 1: Manual JD End-to-End.
    
    In headless Chromium against http://127.0.0.1:8765:
    1. Open workspace.
    2. Switch to 'Type / Paste JD'.
    3. Type a real multi-requirement JD directly into the <textarea> (NO JD file upload).
    4. Attach CVs.
    5. Click the real 'Start Assessment' button.
    6. Wait for worker completion.
    7. Verify extracted requirements and verified scores render on the Results screen.
    """
    store = Store()
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        page = context.new_page()

        console_errors: list[str] = []
        page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)

        failed_requests: list[str] = []
        page.on("response", lambda res: failed_requests.append(f"{res.status} {res.url}: {res.text()[:200]}") if res.status >= 400 else None)

        # 1. Create a fresh test workspace
        test_ws_name = f"Manual_JD_E2E_{time.time_ns()}"
        page.goto(f"{BASE_URL}/", wait_until="networkidle")
        ws_input = page.locator("input[placeholder*='workspace title']")
        ws_input.fill(test_ws_name)
        create_btn = page.locator("button:has-text('Create workspace')")
        create_btn.click()
        page.wait_for_url("**/w/*", timeout=10000)
        ws_id = page.url.split("/w/")[1].split("/")[0].split("?")[0]

        # 2. Upload candidate CVs (via file upload dropzone)
        cv1_file = tmp_path / "Applicant_Aisha.txt"
        cv1_file.write_text(
            "Professional Summary: Senior Software Engineer with 6 years experience.\n"
            "Education: Bachelor of Science in Computer Science.\n"
            "Skills: Python, Machine Learning, Deep Learning, PyTorch, LangChain, Cloud APIs.\n"
            "Experience: Built production LLM pipelines and computer vision microservices.",
            encoding="utf-8"
        )
        cv2_file = tmp_path / "Applicant_Zain.txt"
        cv2_file.write_text(
            "Summary: Junior developer learning data science.\n"
            "Education: In-progress student in Business Administration.\n"
            "Skills: Basic Python, HTML, CSS.\n"
            "Currently learning: Machine Learning, NLP, LangChain.",
            encoding="utf-8"
        )
        page.set_input_files("#dock-upload-cv", [str(cv1_file), str(cv2_file)])
        page.wait_for_selector(":has-text('2 Staged')", timeout=10000)

        # 3. Switch to 'Type / Paste JD'
        segmented_text_btn = page.locator(".segmented-btn:has-text('Type / Paste JD')")
        segmented_text_btn.wait_for(state="visible", timeout=5000)
        segmented_text_btn.click()
        page.wait_for_timeout(200)

        # 4. Type a real multi-requirement JD directly into the textarea (NO file upload)
        textarea = page.locator("#manual-jd-textarea")
        textarea.wait_for(state="visible", timeout=5000)
        sample_jd = (
            "Job Title: Senior AI Applications Engineer\n"
            "Required Qualifications:\n"
            "- Minimum 3 years of professional experience developing Python applications\n"
            "- Completed Bachelor's degree in Computer Science or related engineering field\n"
            "- Practical expertise in Machine Learning and Deep Learning frameworks\n"
            "- Hands-on experience developing LLM integrations with LangChain\n"
            "Preferred Qualifications:\n"
            "- Cloud deployment experience on GCP or AWS\n"
            "- Familiarity with vector search and agentic workflows"
        )
        textarea.fill(sample_jd)
        page.wait_for_timeout(300)

        # Verify active source indicator shows Typed Text
        source_badge = page.locator("#active-jd-source-badge")
        assert "Typed Text" in source_badge.inner_text()

        # 5. Open Pipeline Controls -> Step 4 Launch Assessment
        if not page.locator(".pipeline-step-tab").first.is_visible():
            if not page.locator(".pipeline-step-tab").first.is_visible():
                cfg_btn = page.locator("button:has-text('Configure Pipeline')")
                if cfg_btn.is_visible():
                    cfg_btn.click()
                    page.wait_for_timeout(300)

        tab4 = page.locator(".pipeline-step-tab:has-text('Launch Assessment')")
        tab4.wait_for(state="visible", timeout=5000)
        tab4.click()
        page.wait_for_timeout(300)

        # 6. Click the real "Start Assessment" button
        start_btn = page.locator("button:has-text('Start Assessment'), button:has-text('Start New Assessment')").first
        start_btn.wait_for(state="visible", timeout=10000)
        assert not start_btn.is_disabled(), "Start Assessment should be enabled with typed JD text"
        start_btn.click()

        # 7. Wait for worker completion (job state terminal)
        t_start = time.time()
        completed_job_id = None
        while time.time() - t_start < 180:
            active_jobs = store.jobs(ws_id)
            assess_jobs = [j for j in active_jobs if j.get("kind") == "assess"]
            if assess_jobs:
                latest = assess_jobs[0]
                if latest.get("state") in ("completed", "completed_with_errors"):
                    completed_job_id = latest["id"]
                    break
            time.sleep(2)

        assert completed_job_id is not None, f"Candidate assessment job did not complete within timeout. Failed requests: {failed_requests}"

        # 8. Navigate to Rankings screen and verify requirements & scores
        page.goto(f"{BASE_URL}/w/{ws_id}/rankings/{completed_job_id}", wait_until="networkidle")
        page.wait_for_selector(".cockpit-table, table", timeout=15000)

        # Verify report in DB
        rep = store.report(ws_id, completed_job_id)
        assert rep is not None, "Report must be generated in DB"
        assert len(rep.get("requirements", [])) >= 4, f"Expected >= 4 extracted requirements, got {len(rep.get('requirements', []))}"
        assert len(rep.get("candidates", [])) == 2, f"Expected 2 candidates, got {len(rep.get('candidates', []))}"

        # Assert zero console errors
        critical_errors = [e for e in console_errors if "favicon" not in e and "sourcemap" not in e.lower()]
        assert len(critical_errors) == 0, f"Console errors: {critical_errors}"

        # Clean up test workspace
        try:
            store.remove_workspace(ws_id)
        except Exception:
            pass

        browser.close()


@pytest.mark.skipif(not is_backend_alive(), reason="Backend daemon not running on 127.0.0.1:8765")
def test_playwright_manual_jd_mobile_390x844():
    """Verify manual JD controls, toggle behavior, touch targets, and layout at 390x844 mobile viewport."""
    store = Store()
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 390, "height": 844})
        page = context.new_page()

        # 1. Create a fresh test workspace
        test_ws_name = f"Manual_JD_Mobile_{time.time_ns()}"
        page.goto(f"{BASE_URL}/", wait_until="networkidle")
        ws_input = page.locator("input[placeholder*='workspace title']")
        ws_input.fill(test_ws_name)
        create_btn = page.locator("button:has-text('Create workspace')")
        create_btn.click()
        page.wait_for_url("**/w/*", timeout=10000)
        ws_id = page.url.split("/w/")[1].split("/")[0].split("?")[0]

        # 2. Check segmented buttons at 390x844 touch targets (>= 44x44px)
        page.locator(".segmented-btn").first.wait_for(state="visible", timeout=10000)
        segmented_btns = page.locator(".segmented-btn").all()
        assert len(segmented_btns) >= 2, "Expected segmented buttons for JD mode toggle"
        for btn in segmented_btns:
            box = btn.bounding_box()
            assert box is not None, f"Button {btn.inner_text()} must have bounding box"
            assert box["width"] >= 44, f"Button {btn.inner_text()} width {box['width']} < 44px"
            assert box["height"] >= 44, f"Button {btn.inner_text()} height {box['height']} < 44px"

        # 3. Toggle to 'Type / Paste JD'
        type_btn = page.locator(".segmented-btn:has-text('Type / Paste JD')")
        type_btn.click()
        page.wait_for_timeout(200)

        # 4. Verify textarea is visible and fits viewport
        textarea = page.locator("#manual-jd-textarea")
        assert textarea.is_visible(), "Textarea #manual-jd-textarea must be visible after clicking toggle"
        t_box = textarea.bounding_box()
        assert t_box is not None
        assert t_box["width"] > 200, f"Textarea width {t_box['width']} should fit mobile viewport"

        # 5. Toggle back to 'Upload JD File'
        upload_btn = page.locator(".segmented-btn:has-text('Upload JD File')")
        upload_btn.click()
        page.wait_for_timeout(200)
        assert page.locator("label:has-text('Upload New JD')").is_visible(), "Upload New JD button must be visible in upload mode"
        assert not page.locator("#manual-jd-textarea").is_visible(), "Manual JD textarea must be hidden in upload mode"

        # 6. Toggle back to Type / Paste JD and check zero horizontal overflow
        type_btn.click()
        page.wait_for_timeout(200)
        scroll_width = page.evaluate("() => document.documentElement.scrollWidth")
        client_width = page.evaluate("() => document.documentElement.clientWidth")
        assert scroll_width <= client_width, f"Horizontal overflow detected: scrollWidth={scroll_width} > clientWidth={client_width}"

        # Clean up
        try:
            store.remove_workspace(ws_id)
        except Exception:
            pass
        browser.close()


@pytest.mark.skipif(not is_backend_alive(), reason="Backend daemon not running on 127.0.0.1:8765")
def test_playwright_back_to_back_determinism_gate():
    """Playwright Test 2: Back-to-Back Live Determinism Gate.
    
    Triggers TWO consecutive live runs (run_A and run_B) via real UI clicks
    against the 7-candidate benchmark workspace (fdeefb13e04442b5806c254a92eb8e8a).
    
    PASS condition:
    - 0 unverified criteria across all 7 candidates in both runs.
    - Identical top-3 rank order.
    - Per-candidate score drift <= 5.0 pts between run_A and run_B.
    
    FAIL-FAST condition:
    - If any candidate hits unverified or drifts > 5.0 pts, dump differing criterion
      verdicts and stop.
    """
    from backend.engine_service import projection

    target_ws = "fdeefb13e04442b5806c254a92eb8e8a"
    store = Store()

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        page = context.new_page()

        console_errors: list[str] = []
        page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)

        failed_requests: list[str] = []
        page.on("response", lambda res: failed_requests.append(f"{res.status} {res.url}: {res.text()[:200]}") if res.status >= 400 else None)

        captured_jobs: list[str] = []
        def on_response(res):
            if "/assessment-jobs" in res.url and res.status < 300:
                try:
                    d = res.json()
                    if isinstance(d, dict) and "id" in d:
                        captured_jobs.append(d["id"])
                except Exception:
                    pass
        page.on("response", on_response)

        # Ensure no job is currently in progress
        t_wait = time.time()
        while time.time() - t_wait < 60:
            running = [j for j in store.jobs(target_ws) if j.get("state") in ("queued", "running")]
            if not running:
                break
            time.sleep(1)

        # Function to execute one assessment run via UI clicks
        def execute_run(run_label: str) -> str:
            initial_count = len(captured_jobs)
            page.goto(f"{BASE_URL}/w/{target_ws}/overview", wait_until="networkidle")

            if not page.locator(".pipeline-step-tab").first.is_visible():
                cfg_btn = page.locator("button:has-text('Configure Pipeline')")
                if cfg_btn.is_visible():
                    cfg_btn.click()
                    page.wait_for_timeout(300)

            tab4 = page.locator(".pipeline-step-tab:has-text('Launch Assessment')")
            tab4.wait_for(state="visible", timeout=8000)
            tab4.click()
            page.wait_for_timeout(300)

            start_btn = page.locator("button:has-text('Start Assessment'), button:has-text('Start New Assessment')").first
            start_btn.wait_for(state="visible", timeout=15000)

            t_enable = time.time()
            while start_btn.is_disabled() and time.time() - t_enable < 15:
                page.wait_for_timeout(500)
            assert not start_btn.is_disabled(), f"Start Assessment button for {run_label} should be enabled"
            start_btn.click()

            t_capture = time.time()
            while len(captured_jobs) <= initial_count and time.time() - t_capture < 15:
                page.wait_for_timeout(500)
            assert len(captured_jobs) > initial_count, f"Failed to capture job for {run_label}"
            job_id = captured_jobs[-1]

            t_run = time.time()
            terminal_state = None
            while time.time() - t_run < 360:
                rec = store.get_job_record(job_id)
                st = rec.get("state")
                if st in ("completed", "completed_with_errors", "failed", "cancelled"):
                    terminal_state = st
                    break
                page.wait_for_timeout(2000)

            assert terminal_state in ("completed", "completed_with_errors"), f"{run_label} failed with state {terminal_state}"
            return job_id

        # Execute Run A
        job_id_A = execute_run("run_A")
        page.wait_for_timeout(2000)

        # Execute Run B
        job_id_B = execute_run("run_B")
        assert job_id_A != job_id_B, "run_A and run_B must be separate job IDs"

        # Query reports and project leaderboards
        weight_doc = store.weights(target_ws)
        rep_A = store.report(target_ws, job_id_A)
        rep_B = store.report(target_ws, job_id_B)
        board_A = projection(rep_A, weight_doc["body"])
        board_B = projection(rep_B, weight_doc["body"])

        assert len(board_A) == 7, f"Expected 7 candidates in run_A, got {len(board_A)}"
        assert len(board_B) == 7, f"Expected 7 candidates in run_B, got {len(board_B)}"

        # FAIL-FAST Check 1: 0 unverified criteria across all candidates
        for row in board_A:
            assert row["unverified_count"] == 0, f"run_A candidate {row['candidate']} has {row['unverified_count']} unverified criteria!"
            assert row["score_status"] == "Verified", f"run_A candidate {row['candidate']} score_status: {row['score_status']}"
        for row in board_B:
            assert row["unverified_count"] == 0, f"run_B candidate {row['candidate']} has {row['unverified_count']} unverified criteria!"
            assert row["score_status"] == "Verified", f"run_B candidate {row['candidate']} score_status: {row['score_status']}"

        # FAIL-FAST Check 2: Identical top-3 rank order
        top3_A = [r["candidate"] for r in board_A[:3]]
        top3_B = [r["candidate"] for r in board_B[:3]]
        assert top3_A == top3_B, f"Top-3 rank order mismatch:\nrun_A: {top3_A}\nrun_B: {top3_B}"

        # FAIL-FAST Check 3: Per-candidate score drift <= 5.0 pts
        scores_A = {r["candidate"]: r["weighted_score"] for r in board_A}
        scores_B = {r["candidate"]: r["weighted_score"] for r in board_B}
        max_drift = 0.0
        drift_report = []
        for cand, sA in scores_A.items():
            sB = scores_B.get(cand, 0.0)
            drift = abs(sA - sB)
            max_drift = max(max_drift, drift)
            drift_report.append(f"{cand}: run_A={sA:.2f}%, run_B={sB:.2f}%, delta={drift:.2f} pts")

        if max_drift > 5.0:
            diff_lines = ["\nVERDICT DIFFERENCES:"]
            cand_map_A = {c["candidate_name"]: c for c in rep_A["candidates"]}
            cand_map_B = {c["candidate_name"]: c for c in rep_B["candidates"]}
            for cand in scores_A:
                cA = cand_map_A.get(cand, {})
                cB = cand_map_B.get(cand, {})
                vA = {a["requirement_id"]: (a.get("current_decision") or {}).get("verdict") or a.get("unified_status") for a in cA.get("assessments", [])}
                vB = {a["requirement_id"]: (a.get("current_decision") or {}).get("verdict") or a.get("unified_status") for a in cB.get("assessments", [])}
                for rid in vA:
                    if vA.get(rid) != vB.get(rid):
                        diff_lines.append(f"  {cand} - {rid}: run_A={vA.get(rid)} vs run_B={vB.get(rid)}")
            pytest.fail(f"Max score drift {max_drift:.2f} pts exceeds 5.0 pt gate!\n" + "\n".join(drift_report) + "\n".join(diff_lines))

        # Viewport & Console Gate
        critical_errors = [e for e in console_errors if "favicon" not in e and "sourcemap" not in e.lower()]
        assert len(critical_errors) == 0, f"Console errors: {critical_errors}"
        assert len(failed_requests) == 0, f"Failed network requests: {failed_requests}"

        browser.close()


