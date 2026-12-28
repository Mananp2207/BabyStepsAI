from career_preferences import router as career_router
from job_search_agent import router as job_search_router
from resume_job_matcher import router as match_router
from candidate_verification import router as verification_router
from application_agent import router as application_router
from application_answer_assistant import router as answer_assistant_router
from sarathi import router as sarathi_router
from workflow_orchestrator import router as workflow_router
from onboarding import router as onboarding_router
from job_description_enricher import router as enrichment_router
from ollama_runtime import OLLAMA_LOCK
from ui_theme import apply_ui_theme
from resume_profile_parser import extract_resume_profile
from pathlib import Path
from uuid import uuid4
from datetime import datetime, timezone
from tenant_context import AUTH_MODE, TenantThreadPoolExecutor as ThreadPoolExecutor
from threading import Lock
import json
import os
import sqlite3
import urllib.request
from io import BytesIO
from fastapi import FastAPI, UploadFile, File, HTTPException, Body
from fastapi.responses import HTMLResponse

ROOT = Path(__file__).resolve().parent
STORAGE = ROOT / "private_resumes"

DB = ROOT / "babysteps.db"
# Vercel's Hobby request cap is 4.5 MB including multipart framing.
MAX_SIZE = (3 if os.environ.get("VERCEL") or os.environ.get("BABYSTEPS_DEPLOYMENT_MODE", "").casefold() == "staging" else 5) * 1024 * 1024

from tenant_context import USER_ID, database_path, submit_with_context
from database_adapter import connect_database, postgres_enabled
from deployment_safety import local_schema_bootstrap_enabled, staging_enabled
from private_storage import delete_private_file, resolve_private_file, store_private_file

USER = USER_ID
MODEL = "qwen2.5:3b"
OLLAMA = "http://127.0.0.1:11434/api/generate"

executor = ThreadPoolExecutor(max_workers=1)
lock = Lock()

app = FastAPI(title="BabyStepsAI", docs_url=None if AUTH_MODE == "oidc" else "/docs",
              redoc_url=None if AUTH_MODE == "oidc" else "/redoc",
              openapi_url=None if AUTH_MODE == "oidc" else "/openapi.json")
app.include_router(career_router)
app.include_router(job_search_router)
app.include_router(match_router)
app.include_router(verification_router)
app.include_router(application_router)
app.include_router(answer_assistant_router)
app.include_router(sarathi_router)
app.include_router(onboarding_router)
app.include_router(enrichment_router)
app.include_router(workflow_router)

from authentication import configure_auth_routes
configure_auth_routes(app)

PROFILE_LIST_FIELDS = [
    "education",
    "work_experience",
    "projects",
    "technical_skills",
    "professional_skills",
    "certifications",
    "licenses",
    "spoken_languages",
    "unknown_information",
]
PROFILE_SCALAR_FIELDS = ["full_name", "email", "phone", "linkedin", "github"]
PROFILE_FIELDS = PROFILE_SCALAR_FIELDS + PROFILE_LIST_FIELDS


def now():
    return datetime.now(timezone.utc).isoformat()


def extract_pdf_text(data):
    """Extract selectable text from an in-memory PDF using pypdf."""
    from pypdf import PdfReader

    reader = PdfReader(BytesIO(data), strict=False)
    if reader.is_encrypted:
        raise ValueError("Password-protected PDF.")
    if len(reader.pages) > 30:
        raise OverflowError("Maximum 30 pages.")
    return "\n".join(page.extract_text() or "" for page in reader.pages).strip()


class ClosingConnection(sqlite3.Connection):
    def __exit__(self, exc_type, exc_value, traceback):
        try:
            return super().__exit__(exc_type, exc_value, traceback)
        finally:
            self.close()


def connect():
    db = connect_database(database_path(DB), timeout=30, factory=ClosingConnection)
    db.row_factory = sqlite3.Row
    return db


def initialize():
    with connect() as db:
        db.execute("""
        CREATE TABLE IF NOT EXISTS resumes (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            original_name TEXT NOT NULL,
            stored_name TEXT NOT NULL,
            created_at TEXT NOT NULL,
            active INTEGER NOT NULL DEFAULT 0,
            extracted_text TEXT NOT NULL
        )
        """)

        db.execute("""
        CREATE TABLE IF NOT EXISTS resume_profiles (
            resume_id TEXT PRIMARY KEY,
            status TEXT NOT NULL,
            profile_json TEXT,
            error TEXT,
            updated_at TEXT NOT NULL,
            FOREIGN KEY(resume_id) REFERENCES resumes(id)
        )
        """)


if not postgres_enabled() and local_schema_bootstrap_enabled():
    initialize()


def get_resume(resume_id):
    with connect() as db:
        return db.execute(
            "SELECT * FROM resumes WHERE id=? AND user_id=?",
            (resume_id, USER)
        ).fetchone()


def extract_profile(text):
    return extract_resume_profile(text)

def process_profile(resume_id):
    resume = get_resume(resume_id)

    if not resume:
        return

    try:
        profile = extract_profile(
            resume["extracted_text"]
        )

        with connect() as db:
            db.execute("""
                UPDATE resume_profiles
                SET status=?,
                    profile_json=?,
                    error=NULL,
                    updated_at=?
                WHERE resume_id=?
            """, (
                "completed_unverified",
                json.dumps(profile),
                now(),
                resume_id
            ))

    except Exception as error:
        with connect() as db:
            db.execute("""
                UPDATE resume_profiles
                SET status=?,
                    error=?,
                    updated_at=?
                WHERE resume_id=?
            """, (
                "failed",
                str(error)[:350],
                now(),
                resume_id
            ))


def run_queued(resume_id):
    with connect() as db:
        db.execute("""
            UPDATE resume_profiles
            SET status=?, updated_at=?
            WHERE resume_id=?
        """, ("processing", now(), resume_id))

    process_profile(resume_id)


def enqueue(resume_id):
    if not get_resume(resume_id):
        raise HTTPException(404, "Resume not found")

    with lock:
        with connect() as db:
            current = db.execute(
                "SELECT status FROM resume_profiles WHERE resume_id=?",
                (resume_id,)
            ).fetchone()

            if current and current["status"] in (
                "queued", "processing"
            ):
                return {
                    "resume_id": resume_id,
                    "status": current["status"]
                }

            db.execute("""
                INSERT INTO resume_profiles
                (resume_id,status,profile_json,error,updated_at)
                VALUES(?,?,?,?,?)
                ON CONFLICT(resume_id) DO UPDATE SET
                    status=excluded.status,
                    profile_json=NULL,
                    error=NULL,
                    updated_at=excluded.updated_at
            """, (
                resume_id, "queued", None, None, now()
            ))

        if os.environ.get("VERCEL") or staging_enabled():
            # Vercel may stop this instance when the response returns. Keep the
            # bounded PDF extraction request-scoped so its durable status ends.
            run_queued(resume_id)
        else:
            submit_with_context(executor, run_queued, resume_id)

    return {
        "resume_id": resume_id,
        "status": "queued"
    }


@app.get("/health")
def health():
    return {"status": "ok", "app": "BabyStepsAI"}


@app.post("/resumes")
async def upload_resume(file: UploadFile = File(...)):
    name = Path(file.filename or "resume.pdf").name

    if Path(name).suffix.lower() != ".pdf":
        raise HTTPException(
            400, "Only PDF files are supported."
        )

    data = await file.read(MAX_SIZE + 1)

    if len(data) > MAX_SIZE:
        raise HTTPException(
            413, f"PDF must be {MAX_SIZE // (1024 * 1024)} MB or smaller."
        )

    try:
        text = extract_pdf_text(data)
    except ValueError as error:
        if str(error) == "Password-protected PDF.":
            raise HTTPException(400, str(error))
        raise HTTPException(400, "Could not read PDF.")
    except OverflowError as error:
        raise HTTPException(400, str(error))
    except Exception:
        raise HTTPException(
            400, "Could not read PDF."
        )

    if not text:
        raise HTTPException(
            400, "No selectable text found."
        )

    resume_id = str(uuid4())
    stored_name = resume_id + ".pdf"
    with lock:
        with connect() as db:
            busy = db.execute("""
                SELECT COUNT(*) AS total
                FROM resume_profiles p
                JOIN resumes r ON r.id = p.resume_id
                WHERE r.user_id = ?
                AND p.status IN ('queued', 'processing')
            """, (USER,)).fetchone()["total"]

            if busy:
                raise HTTPException(
                    409,
                    "Please wait for resume parsing to finish "
                    "before replacing your resume."
                )

        store_private_file(STORAGE,stored_name,data,"application/pdf",user_id=str(USER))
        try:
            with connect() as db:
                # Preserve prior records during replacement. Only active=1 is
                # consumed for future applications; verification is resume-scoped
                # and is never inherited. Cleanup eligibility is computed
                # separately, and upload never deletes old files or history.
                db.execute(
                    "UPDATE resumes SET active=0 WHERE user_id=?",
                    (USER,)
                )

                db.execute("""
                    INSERT INTO resumes
                    (id,user_id,original_name,stored_name,
                     created_at,active,extracted_text)
                    VALUES(?,?,?,?,?,1,?)
                """, (
                    resume_id,
                    USER,
                    name,
                    stored_name,
                    now(),
                    text
                ))

        except Exception:
            delete_private_file(STORAGE,stored_name,user_id=str(USER))
            raise

    task = enqueue(resume_id)

    return {
        "id": resume_id,
        "filename": name,
        "active": True,
        "characters_extracted": len(text),
        "ai_status": task["status"],
        "onboarding_url": "/onboarding"
    }


@app.get("/resumes")
def list_resumes():
    with connect() as db:
        rows = db.execute("""
            SELECT
                r.id,
                r.original_name,
                r.created_at,
                r.active,
                COALESCE(
                    p.status, 'not_started'
                ) AS ai_status
            FROM resumes r
            LEFT JOIN resume_profiles p
                ON r.id=p.resume_id
            WHERE r.user_id=?
            ORDER BY r.created_at DESC
        """, (USER,)).fetchall()

    return [dict(row) for row in rows]


def safe_resume_cleanup_plan():
    """Return cleanup eligibility only; this routine never unlinks files or rows.

    Historical application rows keep their resume-version id. Versions needed
    for an active or explicitly retryable attempt are protected. A future
    cleanup operation can remove an eligible inactive PDF while retaining the
    resume/profile/database history, but no cleanup runs in this phase.
    """
    with connect() as db:
        columns = {row[1] for row in db.execute("PRAGMA table_info(applications)")}
        has_apps = bool(columns)
        resumes = db.execute("SELECT id,original_name,stored_name,active FROM resumes WHERE user_id=? ORDER BY created_at DESC", (USER,)).fetchall()
        app_rows = db.execute("SELECT resume_id,state FROM applications WHERE user_id=?", (USER,)).fetchall() if has_apps and "resume_id" in columns else []
    protected = {}
    keep_states = {"queued","opening","filling","paused","failed","needs_user_input","unsupported"}
    for item in app_rows:
        protected.setdefault(item["resume_id"], set()).add(item["state"])
    return [{"resume_id": row["id"], "original_name": row["original_name"],
             "eligible": not bool(row["active"]) and not bool(protected.get(row["id"], set()) & keep_states),
             "reason": ("Active resume is always retained." if row["active"] else
                        "A pending or retryable application still depends on this version." if protected.get(row["id"], set()) & keep_states else
                        "Inactive version has no active or retryable application dependency; no deletion has been performed.")}
            for row in resumes]


def cleanup_old_resume_pdf(resume_id: str, confirmation: str):
    """Delete one eligible inactive PDF only after an explicit confirmation.

    Resume rows, AI profiles, verification records, and application history are
    deliberately retained so prior attempts keep their version identifier.
    This function is never called automatically during upload or startup.
    """
    if confirmation != "DELETE_OLD_RESUME_PDF":
        raise HTTPException(400,"Explicit PDF cleanup confirmation is required.")
    eligible=next((item for item in safe_resume_cleanup_plan() if item["resume_id"]==resume_id),None)
    if not eligible: raise HTTPException(404,"Resume version not found.")
    if not eligible["eligible"]: raise HTTPException(409,eligible["reason"])
    with connect() as db:
        row=db.execute("SELECT stored_name FROM resumes WHERE id=? AND user_id=? AND active=0",(resume_id,USER)).fetchone()
    if not row: raise HTTPException(409,"Only an inactive resume version can be cleaned up.")
    filename=Path(str(row["stored_name"] or ""))
    if filename.name!=str(row["stored_name"] or "") or filename.suffix.casefold()!=".pdf":
        raise HTTPException(409,"Stored resume path is invalid; cleanup was not performed.")
    try: removed=delete_private_file(STORAGE,filename.name,user_id=str(USER))
    except Exception: raise HTTPException(503,"The private resume could not be deleted. Retry after storage is available.") from None
    return {"removed":removed,"history_preserved":True,"resume_id":resume_id}


@app.post("/api/resumes/{resume_id}/cleanup")
def cleanup_resume_endpoint(resume_id: str, payload: dict = Body(...)):
    return cleanup_old_resume_pdf(resume_id,str(payload.get("confirmation") or ""))


@app.post("/resumes/{resume_id}/activate")
def activate_resume(resume_id: str):
    resume=get_resume(resume_id)
    if not resume:
        raise HTTPException(404, "Resume not found")
    try: resolve_private_file(STORAGE,str(resume["stored_name"] or ""),user_id=str(USER))
    except (FileNotFoundError,ValueError,RuntimeError):
        raise HTTPException(409,"This older resume PDF was safely removed. Upload it again before activation.")

    with connect() as db:
        db.execute(
            "UPDATE resumes SET active=0 WHERE user_id=?",
            (USER,)
        )

        db.execute(
            "UPDATE resumes SET active=1 WHERE id=?",
            (resume_id,)
        )

    return {"id": resume_id, "active": True}


@app.post("/resumes/{resume_id}/analyze")
def analyze_resume(resume_id: str):
    return enqueue(resume_id)


@app.get("/resumes/{resume_id}/profile")
def read_profile(resume_id: str):
    if not get_resume(resume_id):
        raise HTTPException(404, "Resume not found")

    with connect() as db:
        row = db.execute(
            "SELECT * FROM resume_profiles WHERE resume_id=?",
            (resume_id,)
        ).fetchone()

    if not row:
        return {
            "status": "not_started",
            "profile": None,
            "error": None
        }

    return {
        "status": row["status"],
        "profile": json.loads(row["profile_json"])
        if row["profile_json"] else None,
        "error": row["error"]
    }


@app.put("/resumes/{resume_id}/profile")
def save_profile(
    resume_id: str,
    payload: dict = Body(...)
):
    if not get_resume(resume_id):
        raise HTTPException(404, "Resume not found")

    if (
        set(payload) != set(PROFILE_FIELDS)
        or any(not isinstance(payload[k], list) for k in PROFILE_LIST_FIELDS)
        or any(not isinstance(payload[k], str) for k in PROFILE_SCALAR_FIELDS)
    ):
        raise HTTPException(
            400, "Invalid candidate profile structure."
        )

    if len(json.dumps(payload)) > 100000:
        raise HTTPException(413, "Profile too large.")

    with connect() as db:
        db.execute("""
            INSERT INTO resume_profiles
            (resume_id,status,profile_json,error,updated_at)
            VALUES(?,?,?,?,?)
            ON CONFLICT(resume_id) DO UPDATE SET
                status=excluded.status,
                profile_json=excluded.profile_json,
                error=NULL,
                updated_at=excluded.updated_at
        """, (
            resume_id,
            "user_reviewed",
            json.dumps(payload),
            None,
            now()
        ))

    return {"status": "user_reviewed"}


@app.get("/", response_class=HTMLResponse)
def home():
    return apply_ui_theme("""
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport"
      content="width=device-width, initial-scale=1">

<title>Dashboard · BabyStepsAI</title>

<style>
body {
    font-family: system-ui, sans-serif;
    max-width: 850px;
    margin: 45px auto;
    padding: 0 20px;
    color: #17202a;
}
.panel {
    border: 1px solid #ddd;
    border-radius: 12px;
    padding: 20px;
    margin: 20px 0;
}
button, input, textarea {
    font: inherit;
    padding: 9px;
    margin: 5px 0;
}
button {
    cursor: pointer;
}
textarea {
    width: 100%;
    box-sizing: border-box;
    font: 13px monospace;
}
textarea[aria-invalid="true"]{border:2px solid #b42318;box-shadow:0 0 0 3px #b4231822}.save-success{color:#137451}.save-error{color:#a3261d}
li {
    margin: 12px 0;
}
.muted {
    color: #667085;
}
</style>
</head>

<body>

<h1>Your job search, in one place</h1>
<p class="muted">Manage your resume, review verified candidate information, and move toward suitable opportunities at your pace.</p>
<p><a href="/candidate-profile">Review candidate profile</a> · <a href="/find-jobs">Find suitable jobs</a> · <a href="/applications">View applications</a></p>

<div class="panel">
    <h2>Resume</h2>

    <p class="muted">
        A replacement becomes active while previous resume
        versions remain stored. Verification is tied to each resume version.
    </p>

    <form id="upload">
        <input
            type="file"
            name="file"
            accept=".pdf"
            required
        >
        <button type="submit">
            Upload resume
        </button>
    </form>

    <p id="status" role="status"></p>
</div>

<div class="panel">
    <h2>Saved resume versions</h2>
    <ul id="resumes"></ul>
</div>

<div class="panel">
    <h2>AI extracted profile</h2>

    <p id="profile-status" role="status" aria-live="polite">
        Upload a resume to get started.
    </p>

    <textarea
        id="profile-json"
        rows="8"
        spellcheck="false"
    ></textarea>

    <p>
        <button id="save" disabled>
            Save reviewed changes
        </button>

        <button id="analyze" disabled>
            Re-analyze resume
        </button>
    </p>

    <p class="muted">
        AI-generated information must be verified
        before submitting job applications.
    </p>
</div>

<script>
let selected = null;

const status = document.getElementById("status");
const pstatus = document.getElementById("profile-status");
const editor = document.getElementById("profile-json");
const save = document.getElementById("save");
const analyze = document.getElementById("analyze");

async function request(url, options) {
    const response = await fetch(url, options);
    const data = await response.json();

    if (!response.ok) {
        throw new Error(
            typeof data.detail === "string"
                ? data.detail
                : JSON.stringify(data.detail)
        );
    }

    return data;
}

async function refresh() {
    const data = await request("/resumes");
    const list = document.getElementById("resumes");

    list.replaceChildren();

    if (!data.length) {
        selected = null;
        editor.value = "";
        save.disabled = true;
        analyze.disabled = true;
        pstatus.textContent = "Upload a resume to get started.";
        return;
    }

    for (const item of data) {
        const li = document.createElement("li");

        const name = document.createElement("strong");
        name.textContent = item.original_name + (item.active ? " (active)" : "");

        li.append(name);

        if (!item.active) {
            const activate = document.createElement("button");
            activate.textContent = "Activate this resume";
            activate.onclick = async () => {
                await request("/resumes/" + encodeURIComponent(item.id) + "/activate", {method: "POST"});
                selected = item.id;
                await refresh();
            };
            li.append(activate);
        }

        const info = document.createElement("span");
        info.textContent = " - AI: " + item.ai_status + " ";
        li.append(info);

        const view = document.createElement("button");
        view.textContent = "View Profile";
        view.onclick = () => selectResume(item.id);
        li.append(view);

        list.append(li);
    }

    if (!selected || !data.some(item => item.id === selected)) {
        await selectResume(data[0].id);
    }
}

async function selectResume(id) {
    selected = id;
    analyze.disabled = false;
    save.disabled = true;
    await loadProfile();
}

async function loadProfile() {
    if (!selected) return;

    try {
        const data = await request(
            "/resumes/" + encodeURIComponent(selected)
            + "/profile"
        );

        pstatus.textContent = "AI status: " + data.status +
            (data.error ? " - " + data.error : "");

        if (data.profile) {
            editor.value = JSON.stringify(
                data.profile, null, 2
            );
            save.disabled = false;
        } else {
            editor.value = "";
            save.disabled = true;
        }

    } catch (error) {
        pstatus.textContent = error.message;
    }
}

document.getElementById("upload").onsubmit = async event => {
    event.preventDefault();

    if (!confirm(
        "Upload a new active resume? Your previous resume " +
        "version and AI profile will be retained."
    )) return;

    status.textContent = "Uploading...";

    try {
        const data = await request("/resumes", {
            method: "POST",
            body: new FormData(event.target)
        });

        status.textContent =
            "Uploaded: " + data.filename + ". AI queued.";

        event.target.reset();
        selected = data.id;

        window.location.assign(data.onboarding_url || "/onboarding");

    } catch (error) {
        status.textContent = error.message;
    }
};

save.onclick = async () => {
    save.disabled=true;save.setAttribute("aria-busy","true");editor.removeAttribute("aria-invalid");pstatus.className="";
    try {
        const profile = JSON.parse(editor.value);

        const saved=await request(
            "/resumes/" + encodeURIComponent(selected)
            + "/profile",
            {
                method: "PUT",
                headers: {
                    "Content-Type": "application/json"
                },
                body: JSON.stringify(profile)
            }
        );
        if(saved.status!=="user_reviewed")throw new Error("The server did not confirm the profile save.");
        const persisted=await request("/resumes/"+encodeURIComponent(selected)+"/profile");
        const canonical=value=>Array.isArray(value)?"["+value.map(canonical).join(",")+"]":value&&typeof value==="object"?"{"+Object.keys(value).sort().map(k=>JSON.stringify(k)+":"+canonical(value[k])).join(",")+"}":JSON.stringify(value);
        if(persisted.status!=="user_reviewed"||canonical(persisted.profile)!==canonical(profile))throw new Error("The saved profile could not be verified. No success confirmation was shown.");
        editor.value=JSON.stringify(persisted.profile,null,2);
        pstatus.className="save-success";pstatus.textContent="Profile corrections saved and verified.";
        await refresh();
        pstatus.className="save-success";pstatus.textContent="Profile corrections saved and verified.";

    } catch (error) {
        pstatus.className="save-error";pstatus.textContent =
            "Save failed: " + error.message;
        editor.setAttribute("aria-invalid","true");editor.focus();
    } finally {
        save.disabled=false;save.removeAttribute("aria-busy");
    }
};

analyze.onclick = async () => {
    if (!confirm(
        "Re-analyze this resume? Existing corrections will be replaced."
    )) return;

    try {
        await request(
            "/resumes/" + encodeURIComponent(selected)
            + "/analyze",
            {method: "POST"}
        );

        await loadProfile();
        await refresh();

    } catch (error) {
        pstatus.textContent = error.message;
    }
};

setInterval(async () => {
    if (!selected) return;

    try {
        const data = await request(
            "/resumes/" + encodeURIComponent(selected)
            + "/profile"
        );

        if (
            ["queued", "processing"].includes(data.status) ||
            pstatus.textContent.includes("processing") ||
            pstatus.textContent.includes("queued")
        ) {
            await loadProfile();
            await refresh();
        }
    } catch (error) {
        // Retry on the next interval.
    }
}, 4000);

refresh().catch(error => {
    status.textContent = error.message;
});
</script>

</body>
</html>
""")
