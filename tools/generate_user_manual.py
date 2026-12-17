"""Generate the official AIUB Student Bot User Manual PDF (docs/AIUB_Student_Bot_User_Manual.pdf).

Run anytime features or commands change:
    python tools/generate_user_manual.py
"""

from __future__ import annotations

import base64
import datetime as dt
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
LOGO_PATH = PROJECT_ROOT / "assets" / "aiub_logo.png"
OUTPUT_PDF = PROJECT_ROOT / "docs" / "AIUB_Student_Bot_User_Manual.pdf"

EDGE_CANDIDATES = (
    Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
    Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
    Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
    Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
)


def _find_browser() -> Path:
    for candidate in EDGE_CANDIDATES:
        if candidate.exists():
            return candidate
    for name in ("msedge", "google-chrome", "chromium", "chromium-browser"):
        found = shutil.which(name)
        if found:
            return Path(found)
    raise FileNotFoundError("Could not find Microsoft Edge or Google Chrome to render the PDF.")


def _logo_data_uri() -> str:
    if not LOGO_PATH.exists():
        return ""
    b64 = base64.b64encode(LOGO_PATH.read_bytes()).decode("ascii")
    return f"data:image/png;base64,{b64}"


def build_html(updated_date: str, portal_url: str, repo_url: str) -> str:
    logo_uri = _logo_data_uri()
    logo_img = f'<img src="{logo_uri}" alt="AIUB Logo" class="cover-logo" />' if logo_uri else ""
    header_logo = f'<img src="{logo_uri}" alt="AIUB" class="mini-logo" />' if logo_uri else ""

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<title>AIUB Student Bot (Zoro) — Official User Manual</title>
<style>
  @page {{
    size: A4;
    margin: 18mm 16mm 18mm 16mm;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    font-family: "Segoe UI", -apple-system, BlinkMacSystemFont, Roboto, Helvetica, Arial, sans-serif;
    color: #0f172a;
    line-height: 1.55;
    font-size: 10.5pt;
    margin: 0;
    padding: 0;
  }}
  .cover {{
    page-break-after: always;
    display: flex;
    flex-direction: column;
    justify-content: space-between;
    min-height: 255mm;
    padding: 18mm 12mm;
    background: linear-gradient(160deg, #071936 0%, #0b3575 55%, #0052a5 100%);
    color: #ffffff;
    border-radius: 14px;
  }}
  .cover-top {{
    display: flex;
    align-items: center;
    gap: 16px;
  }}
  .cover-logo {{
    width: 78px;
    height: 78px;
    border-radius: 50%;
    background: #ffffff;
    padding: 5px;
    box-shadow: 0 8px 24px rgba(0, 0, 0, 0.3);
  }}
  .badge {{
    display: inline-block;
    background: rgba(255, 255, 255, 0.16);
    border: 1px solid rgba(255, 255, 255, 0.35);
    color: #e0f2fe;
    padding: 4px 12px;
    border-radius: 999px;
    font-size: 9pt;
    font-weight: 600;
    letter-spacing: 0.4px;
    margin-bottom: 14px;
  }}
  .cover h1 {{
    font-size: 32pt;
    line-height: 1.15;
    margin: 0 0 12px 0;
    font-weight: 800;
  }}
  .cover .subtitle {{
    font-size: 13pt;
    color: #dbeafe;
    max-width: 520px;
    margin: 0 0 26px 0;
  }}
  .cover-cards {{
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 12px;
    margin-top: 12px;
  }}
  .cover-card {{
    background: rgba(255, 255, 255, 0.11);
    border: 1px solid rgba(255, 255, 255, 0.22);
    border-radius: 10px;
    padding: 12px 14px;
  }}
  .cover-card strong {{
    display: block;
    font-size: 10pt;
    color: #ffffff;
    margin-bottom: 3px;
  }}
  .cover-card span {{
    font-size: 9pt;
    color: #bfdbfe;
  }}
  .cover-footer {{
    border-top: 1px solid rgba(255, 255, 255, 0.22);
    padding-top: 14px;
    font-size: 9.2pt;
    color: #dbeafe;
    display: flex;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 8px;
  }}
  .section-header {{
    display: flex;
    align-items: center;
    gap: 10px;
    border-bottom: 2px solid #0052a5;
    padding-bottom: 6px;
    margin-top: 22px;
    margin-bottom: 12px;
    page-break-after: avoid;
  }}
  .mini-logo {{
    width: 24px;
    height: 24px;
    border-radius: 50%;
  }}
  h2 {{
    font-size: 15pt;
    color: #0b3575;
    margin: 0;
    font-weight: 700;
  }}
  h3 {{
    font-size: 11.5pt;
    color: #0052a5;
    margin: 14px 0 6px 0;
    page-break-after: avoid;
  }}
  p {{ margin: 6px 0; }}
  ul, ol {{ margin: 6px 0 10px 0; padding-left: 20px; }}
  li {{ margin-bottom: 4px; }}
  code {{
    background: #eff6ff;
    color: #1e3a8a;
    padding: 1.5px 5px;
    border-radius: 4px;
    font-family: Consolas, "Cascadia Code", monospace;
    font-size: 9.2pt;
    border: 1px solid #dbeafe;
  }}
  .callout {{
    background: #f0f9ff;
    border-left: 4px solid #0284c7;
    padding: 10px 14px;
    border-radius: 0 8px 8px 0;
    margin: 12px 0;
    page-break-inside: avoid;
  }}
  .callout.warn {{
    background: #fffbeb;
    border-left-color: #d97706;
  }}
  .callout.success {{
    background: #f0fdf4;
    border-left-color: #16a34a;
  }}
  .callout strong {{
    color: #0f172a;
  }}
  table {{
    width: 100%;
    border-collapse: collapse;
    margin: 10px 0 14px 0;
    font-size: 9.2pt;
  }}
  th {{
    background: #0b3575;
    color: #ffffff;
    text-align: left;
    padding: 7px 9px;
    font-weight: 600;
  }}
  td {{
    border-bottom: 1px solid #cbd5e1;
    padding: 6px 9px;
    vertical-align: top;
  }}
  tr:nth-child(even) td {{
    background: #f8fafc;
  }}
  tr {{ page-break-inside: avoid; }}
  .step-box {{
    border: 1px solid #cbd5e1;
    border-radius: 8px;
    padding: 10px 13px;
    margin: 8px 0;
    background: #ffffff;
    page-break-inside: avoid;
  }}
  .step-num {{
    display: inline-block;
    background: #0052a5;
    color: #ffffff;
    width: 20px;
    height: 20px;
    line-height: 20px;
    text-align: center;
    border-radius: 50%;
    font-size: 8.8pt;
    font-weight: 700;
    margin-right: 6px;
  }}
  .page-break {{ page-break-before: always; }}
  .footer-note {{
    margin-top: 20px;
    padding-top: 10px;
    border-top: 1px solid #cbd5e1;
    font-size: 8.8pt;
    color: #475569;
    text-align: center;
  }}
</style>
</head>
<body>

<!-- COVER PAGE -->
<div class="cover">
  <div>
    <div class="cover-top">
      {logo_img}
      <div>
        <div style="font-size:10.5pt;letter-spacing:1px;text-transform:uppercase;color:#93c5fd;font-weight:700;">
          American International University-Bangladesh
        </div>
        <div style="font-size:12pt;color:#ffffff;font-weight:600;">
          Official Student Companion for Discord
        </div>
      </div>
    </div>

    <div style="margin-top: 38px;">
      <div class="badge">OFFICIAL USER MANUAL &bull; AMERICAN INTERNATIONAL UNIVERSITY-BANGLADESH</div>
      <h1>AIUB Student Bot</h1>
      <p class="subtitle">
        A 24/7 academic Discord assistant for students across all faculties of American International
        University-Bangladesh (AIUB) &mdash; providing live official notices and news, faculty-wide
        guided course hubs, weekly routine generation, exam seat lookup, voice assistance, and
        automated student verification.
      </p>
    </div>

    <div class="cover-cards">
      <div class="cover-card">
        <strong>Automated 24/7 AIUB Verification</strong>
        <span>AIUB Student ID verification and 6-digit @student.aiub.edu email confirmation with immediate role assignment.</span>
      </div>
      <div class="cover-card">
        <strong>Multilingual Chat &amp; Voice Support</strong>
        <span>Supports English and Bangla (&#2476;&#2494;&#2434;&#2482;&#2494;) in text and voice channels with live Bangladesh &amp; UTC clock awareness.</span>
      </div>
      <div class="cover-card">
        <strong>Guided Course Hubs &amp; Routine PNG</strong>
        <span>Structured learning hubs across all 16 AIUB departments (1,320 courses) and downloadable Academic Class Routine PNG export.</span>
      </div>
      <div class="cover-card">
        <strong>Privacy &amp; Data Protection</strong>
        <span>Never requests AIUB Portal passwords. Encrypted opt-in records and strict PII filtering before AI processing.</span>
      </div>
    </div>
  </div>

  <div class="cover-footer">
    <div><strong>Bot Tag:</strong> AIUB Student Bot#8436 (ID: 1580626308898230455)</div>
    <div><strong>Last Updated:</strong> {updated_date}</div>
    <div><strong>Verification Portal:</strong> {portal_url}</div>
  </div>
</div>

<!-- SECTION 1: GETTING STARTED & VERIFICATION -->
<div class="section-header">
  {header_logo}
  <h2>1. Getting Started &amp; 24/7 Automatic AIUB Student Verification</h2>
</div>

<p>
  To keep AIUB Discord communities safe and exclusive to real students, <strong>AIUB Student Bot (Zoro)</strong>
  provides a <strong>100% automatic 24/7 verification system</strong> — no manual admin approval wait required.
</p>

<div class="step-box">
  <span class="step-num">1</span><strong>Open the Verification Portal from <code>#rules</code></strong><br/>
  All server sections are protected behind the <strong><code>#rules</code> Security Gate</strong> until verified.
  Click <strong>Verify AIUB Student ID</strong> inside <code>#rules</code> (or open
  <code>{portal_url}/verify</code>). Already verified on another AIUB server? Click <strong>I Verified &mdash; Unlock Server</strong>
  in <code>#rules</code> to unlock all sections immediately.
</div>

<div class="step-box">
  <span class="step-num">2</span><strong>Sign In with Discord</strong><br/>
  Click <strong>Sign in with Discord</strong> and authorize the bot. This links your Discord account
  and allows the bot to add you to the server and assign the <code>Verified AIUB Student</code> role.
</div>

<div class="step-box">
  <span class="step-num">3</span><strong>Enter Your AIUB ID &amp; Upload Your ID Card (Front &amp; Back)</strong><br/>
  Enter your official AIUB Student ID in <code>XX-XXXXX-X</code> format (for example, <code>26-65459-2</code>),
  then attach clear photos of both the <strong>front</strong> and <strong>back</strong> of your AIUB Student ID card.
  The portal checks image clarity locally in your browser before proceeding.
</div>

<div class="step-box">
  <span class="step-num">4</span><strong>Request &amp; Enter Your 6-Digit @student.aiub.edu Code</strong><br/>
  Click <strong>Send Verification Code</strong>. A 6-digit OTP is emailed strictly to
  <code>&lt;your-id&gt;@student.aiub.edu</code>. Enter the code and click <strong>Verify &amp; Join Automatically</strong>.
</div>

<div class="callout warn">
  <strong>Can&rsquo;t find the verification email in Outlook?</strong><br/>
  Check your <strong>Junk Email</strong> folder, your <strong>Other</strong> tab (Focused Inbox), or search
  for <code>AIUB Student Bot</code> in Outlook Web / the Outlook app. Mark the sender as <strong>Not Junk</strong>
  so future emails arrive straight in your main inbox.
</div>

<div class="callout success">
  <strong>Instant Access:</strong> Once your 6-digit code is confirmed, Zoro immediately admits you to every shared
  server, assigns the <code>Verified AIUB Student</code> role (unlocking all sections), introduces you in the server&rsquo;s
  general chat, sends a welcome DM + congratulatory email to your <code>@student.aiub.edu</code> inbox, and deletes any
  temporary ID blobs! Already verified in another server? Just run <code>/verify-status</code> to sync your role right away.
</div>

<!-- SECTION 2: CHATTING WITH ZORO -->
<div class="section-header">
  {header_logo}
  <h2>2. Talking to Zoro (DM Inbox &amp; Server Chat)</h2>
</div>

<p>
  The bot uses the global wake-word nickname <strong>Zoro</strong> across connected Discord servers and direct messages.
  It automatically responds in the student&rsquo;s language &mdash; <strong>English</strong> or <strong>Bangla (&#2476;&#2494;&#2434;&#2482;&#2494;)</strong>,
  including Romanized Bengali &mdash; maintains real-time <strong>Bangladesh (UTC+6)</strong> and <strong>Global (UTC)</strong>
  date and time awareness, and adjusts response length to match the scope of the inquiry.
</p>

<ul>
  <li><strong>Adaptive Situational Tone:</strong> Automatically shifts between a <strong>calm, mature counselor &amp; empathetic listener</strong> (when talking about life, stress, or personal challenges), a <strong>patient academic mentor/teacher</strong> (for study guidance), and a <strong>casual campus friend</strong> (for everyday chat).</li>
  <li><strong>Direct Messages (DM Inbox):</strong> Simply message <strong>AIUB Student Bot</strong> directly in your Discord DMs — no prefix or slash command needed!</li>
  <li><strong>Server Channels:</strong> Call <code>Zoro</code> by name (e.g., <em>&ldquo;Zoro, explain pointers in C++&rdquo;</em>), mention <code>@AIUB Student Bot</code>, or reply to any of Zoro&rsquo;s messages.</li>
  <li><strong>Fresh Conversation:</strong> Run <code>/chat-reset</code> anytime to clear your recent chat memory with Zoro.</li>
</ul>

<!-- SECTION 3: VOICE CHAT -->
<div class="section-header">
  {header_logo}
  <h2>3. Low-Latency Voice Chat &amp; Live VC Microphone</h2>
</div>

<p>
  Students can talk to <strong>Zoro</strong> live inside any Discord Voice Channel with low-latency neural speech
  (<code>en-US-AndrewNeural</code>) and Discord End-to-End Encryption (DAVE) support.
</p>

<ul>
  <li><strong>Join Voice Channel:</strong> Join a VC and run <code>/voice-join</code>. Zoro joins your channel and starts listening automatically.</li>
  <li><strong>Speak Directly to Zoro:</strong> Say Zoro&rsquo;s nickname naturally into your mic — for example: <em>&ldquo;Zoro, can you hear me?&rdquo;</em> or <em>&ldquo;Zoro, give me a quick summary of OS deadlocks.&rdquo;</em></li>
  <li><strong>Type-to-Speak in VC:</strong> Use <code>/voice-chat prompt:...</code> if you want Zoro to reply out loud in voice without using your microphone.</li>
  <li><strong>Leave Voice Channel:</strong> Run <code>/voice-leave</code> when finished (Zoro also auto-disconnects after idle timeout).</li>
</ul>

<!-- SECTION 4: AI TUTOR & EMAILS -->
<div class="section-header page-break">
  {header_logo}
  <h2>4. AI Study Partner &amp; Faculty Email Assistant</h2>
</div>

<h3>Interactive Course Guided Learning Hubs</h3>
<p>
  In servers where your admin has enabled AIUB department sections (such as <code>AIUB &mdash; CSE Courses</code>,
  <code>AIUB &mdash; EEE Courses</code>, <code>AIUB &mdash; BBA Courses</code>, <code>AIUB &mdash; Law</code>,
  or <code>AIUB &mdash; Pharmacy</code>), every course channel (e.g., <code>#object-oriented-programming-1</code>,
  <code>#discrete-mathematics</code>) includes a pinned <strong>Guided Learning Hub</strong> with 4 buttons:
  <strong>Course Roadmap</strong>, <strong>Guided Lesson</strong>, <strong>Practice Quiz</strong>, and
  <strong>Ask a Doubt</strong> &mdash; supporting both English and Bangla.
</p>

<h3>AI Study &amp; Problem-Solving (<code>/ask</code> &amp; <code>/tutor</code>)</h3>
<ul>
  <li><code>/ask question:...</code> — Ask theoretical, analytical, programming, engineering, business, or campus-life questions.</li>
  <li><code>/tutor topic:... problem:...</code> — Get structured, step-by-step tutoring tailored for AIUB coursework (Data Structures, Algorithms, Calculus, Physics, Circuits, Accounting, etc.).</li>
</ul>

<h3>Faculty Email Assistant (<code>/email</code>)</h3>
<ul>
  <li><code>/email purpose:... details:...</code> — Generates a polite, professional academic email draft (makeup exam, consultation request, absence notice, grade review, thesis/internship inquiry).</li>
  <li>For your privacy, drafts always use <code>[Your Full Name]</code> and <code>[Your AIUB Student ID]</code> placeholders so you never have to share personal details with AI.</li>
</ul>

<!-- SECTION 5: NOTICES & APPLICATIONS -->
<div class="section-header">
  {header_logo}
  <h2>5. Official AIUB Notices, Direct PDFs &amp; Applications</h2>
</div>

<p>
  AIUB Student Bot polls <code>https://www.aiub.edu/category/notices</code> and
  <code>https://www.aiub.edu/category/news-events</code> continuously every <strong>60 seconds</strong> (with automatic multi-endpoint failover),
  delivers interactive notice cards with a <strong>Details</strong> button and a <strong>Select a PDF to send to your DM</strong>
  dropdown (sending the actual <code>.pdf</code> file directly to your Discord inbox), and syncs a <strong>50-page official
  <code>aiub.edu</code> Knowledge Base</strong> covering all 5 faculties (<strong>FST, FE, FBA, FASS, FHLS</strong>),
  all 16 departments, admission eligibility, scholarships, and faculty directories.
</p>

<ul>
  <li><code>/notices</code> — View the latest official AIUB notices along with direct links and PDF links.</li>
  <li><code>/news</code> — View the latest official AIUB News &amp; Events (seminars, job fairs, workshops, club events &amp; campus highlights).</li>
  <li><code>/dm-notices</code> — Opt in or out of receiving new official AIUB notices &amp; news directly in your Discord DM inbox.</li>
  <li><code>/remember</code> &amp; <code>/memory-search</code> — Submit and search verified temporary (7d/30d) or permanent AIUB facts, fact-checked against official <code>aiub.edu</code> records and strict privacy guardrails before being served.</li>
  <li><code>/applications</code> — Search official AIUB forms, portals, and student application links (course drop, makeup exam, transcript, clearance, probation, etc.).</li>
</ul>

<!-- SECTION 6: PRIVATE GRADES, SCHEDULES & EXAM SEATS -->
<div class="section-header">
  {header_logo}
  <h2>6. Private Encrypted Grades, Class Schedules &amp; Exam Seat Plans</h2>
</div>

<h3>Interactive Weekly Routine Builder &amp; PNG Image (<code>/routine</code>)</h3>
<p>
  Build your full weekly AIUB timetable inside Discord and export it as a high-resolution <strong>PNG image</strong>:
</p>
<ul>
  <li><code>/routine</code> — Opens the interactive Weekly Routine Builder. Click <strong>&#10133; Add Course</strong> to enter each course (day, course name, time, room/section), repeat for all courses in your week, then click <strong>&#9989; OK &mdash; Get Routine Image</strong> to receive your complete <strong>Academic Class Routine (Laser Print Edition)</strong> 2D Matrix + Course &amp; Classroom Directory as a downloadable <strong>PNG image</strong>!</li>
  <li><code>/routine-add</code> &amp; <code>/routine-remove</code> — Quick slash shortcuts to add or remove a single slot (with automatic chronological sorting and time-clash warnings).</li>
  <li><code>/schedule</code> — View your complete day-by-day weekly timetable privately anytime and re-download the PNG image.</li>
</ul>

<h3>Private Grades &amp; File Imports</h3>
<p>
  Export your own grade report or class schedule from <code>portal.aiub.edu</code> (PDF, Excel, CSV, or JSON)
  and upload it with <code>/import-grades</code> or <code>/import-schedule</code>.
</p>
<ul>
  <li><strong>In-Memory Parsing:</strong> Uploaded files are parsed in memory and immediately discarded — raw files are never stored on disk.</li>
  <li><strong>Encrypted Opt-In Only:</strong> Parsed records are saved only if you opt in, encrypted at rest with Fernet symmetric encryption.</li>
  <li><strong>Private Replies Only:</strong> <code>/grades</code> and <code>/schedule</code> always respond ephemerally (visible only to you).</li>
  <li><strong>Instant Deletion:</strong> Run <code>/delete-my-data</code> at any time to permanently erase all your saved records.</li>
</ul>

<h3>Exam Seat Plan Lookup</h3>
<ul>
  <li><code>/verify-id</code> — Privately link your AIUB Student ID (stored as a keyed HMAC hash) for personal seat lookups.</li>
  <li><code>/seat</code> — View only your own midterm/final exam room, building, date, time slot, and seat number (when officially published) in a private ephemeral reply.</li>
</ul>

<!-- SECTION 7: PRIVACY, SECURITY & SUPPORT -->
<div class="section-header page-break">
  {header_logo}
  <h2>7. Privacy, Security &amp; Support</h2>
</div>

<div class="callout">
  <strong>Core Privacy Guarantees:</strong>
  <ul>
    <li><strong>Never asks for AIUB Portal passwords or cookies:</strong> Do not share your portal password anywhere on Discord.</li>
    <li><strong>No PII sent to Gemini AI:</strong> Student IDs (<code>XX-XXXXX-X</code>), <code>@student.aiub.edu</code> emails, grades, schedules, and credentials are blocked before any AI prompt is sent.</li>
    <li><strong>Zero-Knowledge ID Card Verification:</strong> Verification photos are processed safely and purged immediately upon completion; only your verification status and hashed ID are kept.</li>
    <li><strong>Automatic Creator Alerting &amp; Bug Reports:</strong> If anything breaks, Zoro notifies the creator automatically. You can also report an issue anytime with <code>/report-bug</code>.</li>
  </ul>
</div>

<!-- COMPLETE COMMAND REFERENCE -->
<div class="section-header">
  {header_logo}
  <h2>8. Quick Slash Command Reference</h2>
</div>

<table>
  <thead>
    <tr>
      <th style="width:27%;">Command</th>
      <th style="width:17%;">Category</th>
      <th>What It Does</th>
    </tr>
  </thead>
  <tbody>
    <tr><td><code>/help</code></td><td>General</td><td>Show the interactive AIUB Student Bot command guide.</td></tr>
    <tr><td><code>/ask</code>, <code>/tutor</code></td><td>AI Study</td><td>Ask questions or get step-by-step tutoring for any AIUB subject.</td></tr>
    <tr><td><code>/email</code></td><td>Academic</td><td>Draft a polite faculty email with safe privacy placeholders.</td></tr>
    <tr><td><code>/notices</code>, <code>/news</code>, <code>/applications</code></td><td>AIUB Info</td><td>Check latest official AIUB notices (with PDFs), News &amp; Events, and campus applications.</td></tr>
    <tr><td><code>/dm-notices</code></td><td>AIUB Info</td><td>Toggle automatic AIUB notice alerts in your Discord DM inbox.</td></tr>
    <tr><td><code>/remember</code>, <code>/memory-search</code></td><td>AIUB Memory</td><td>Submit and search verified temporary or permanent AIUB information.</td></tr>
    <tr><td><code>/voice-join</code>, <code>/voice-leave</code></td><td>Voice</td><td>Have Zoro join or leave your current Voice Channel.</td></tr>
    <tr><td><code>/voice-chat</code></td><td>Voice</td><td>Type a message and hear Zoro reply aloud in VC.</td></tr>
    <tr><td><code>/chat-reset</code></td><td>Chat</td><td>Clear your personal short-term conversation memory.</td></tr>
    <tr><td><code>/verify-status</code></td><td>Verification</td><td>Check and sync your Verified AIUB Student role.</td></tr>
    <tr><td><code>/verify-id</code>, <code>/seat</code></td><td>Exams</td><td>Privately link your AIUB ID and check your personal exam seat plan.</td></tr>
    <tr><td><code>/import-grades</code>, <code>/grades</code></td><td>Records</td><td>Import and privately view your Fernet-encrypted semester grades.</td></tr>
    <tr><td><code>/routine</code></td><td>Routine</td><td>Interactive Weekly Routine Builder (Add Courses &rarr; click <strong>OK</strong> &rarr; get downloadable PNG image).</td></tr>
    <tr><td><code>/routine-add</code>, <code>/routine-remove</code></td><td>Routine</td><td>Quick slash shortcuts to add or remove a class slot (with clash detection).</td></tr>
    <tr><td><code>/import-schedule</code>, <code>/schedule</code></td><td>Records</td><td>Import or privately view your organized weekly class timetable.</td></tr>
    <tr><td><code>/delete-my-data</code></td><td>Privacy</td><td>Permanently erase all of your stored grades, schedules, and ID data.</td></tr>
    <tr><td><code>/report-bug</code></td><td>Support</td><td>Send a bug report or feedback directly to the bot creator.</td></tr>
  </tbody>
</table>

<div class="footer-note">
  <strong>AIUB Student Bot (Zoro)</strong> &bull; GitHub: {repo_url} &bull; Portal: {portal_url}<br/>
  Unofficial student-built companion for American International University-Bangladesh (AIUB).
</div>

</body>
</html>
"""


def generate_pdf(
    portal_url: str = "https://aiub-student-bot.onrender.com",
    repo_url: str = "https://github.com/Muhtasin-Ul-Azam/aiub-student-bot",
) -> Path:
    browser = _find_browser()
    OUTPUT_PDF.parent.mkdir(parents=True, exist_ok=True)
    updated_date = dt.datetime.now().strftime("%B %d, %Y")
    html = build_html(updated_date=updated_date, portal_url=portal_url, repo_url=repo_url)

    with tempfile.TemporaryDirectory() as tmpdir:
        html_path = Path(tmpdir) / "user_manual.html"
        html_path.write_text(html, encoding="utf-8")
        cmd = [
            str(browser),
            "--headless=new",
            "--disable-gpu",
            "--no-sandbox",
            "--no-pdf-header-footer",
            f"--print-to-pdf={OUTPUT_PDF}",
            html_path.as_uri(),
        ]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=45)
        if result.returncode != 0 or not OUTPUT_PDF.exists():
            raise RuntimeError(f"PDF generation failed (rc={result.returncode}): {result.stderr}")

    return OUTPUT_PDF


if __name__ == "__main__":
    portal = sys.argv[1] if len(sys.argv) > 1 else "https://aiub-student-bot.onrender.com"
    pdf_path = generate_pdf(portal_url=portal)
    print(f"Generated User Manual PDF: {pdf_path} ({pdf_path.stat().st_size:,} bytes)")
