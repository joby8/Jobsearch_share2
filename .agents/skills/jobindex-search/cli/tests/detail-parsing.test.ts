import { describe, expect, test } from "bun:test";
import { parseDetailPage } from "../src/commands/detail";

// Jobindex redesigned its detail pages; every selector the old parser used
// (job-text, jix-info, jix_robotjob--area, jix-toolbar-top__company) is gone
// from live pages, so detail returned null company/location/date, CSS-comment
// text as the deadline, and an external ATS URL as its own id/url - exit 0,
// nothing signalling breakage (review finding F14, 2026-08-19, measured on
// 5/5 live postings). These fixtures are trimmed from live pages captured
// 2026-08-19: the jobindex-native "jd-*" shape and the external-ATS
// (hr-manager/Talentech) passthrough shape.

const NATIVE_PAGE = `<!DOCTYPE html>
<html lang="da">
<head>
  <title>VELLIV - Udvikler til Camunda/AWS</title>
  <meta property="og:title" content="Udvikler til Camunda/AWS" />
  <meta property="og:url" content="https://www.jobindex.dk/jobannonce/h1690934" />
  <meta property="og:description" content="VELLIV" />
</head>
<body>
  <div class="jd-appetizer">
    <h1>Udvikler til Camunda/AWS</h1>
  </div>
  <div id="container" class="container">
    <div class="row">
      <div class="twelve columns jd-details">
        <div class="jd-description">
          <p class="appetizer">En virksomhed med mere end 100 &aring;rs historie, der samtidig er cloud-only, er ikke hverdagskost.</p>
          <p>Hos Velliv f&aring;r du mulighed for at arbejde med Camunda, AWS og automatisering af processer.</p>
        </div>
      </div>
      <div class="four columns jd-facts">
        <div class="jd-type">
          <h3>Jobtype:</h3>
          <p>Fast</p>
        </div>
        <div class="jd-workhours">
          <h3>Arbejdstid:</h3>
          <p>Fuldtid</p>
        </div>
        <div class="jd-worktime">
          <h3>Arbejdsdage:</h3>
          <p>Dag</p>
        </div>
        <div class="jd-deadline">
          <h3>Ans&oslash;gningsfrist:</h3>
          <p>13. september 2026</p>
        </div>
        <div class="jd-location">
          <h3>Arbejdssted:</h3>
          <p>Ballerup</p>
        </div>
      </div>
    </div>
  </div>
</body>
</html>`;

// The external shape: an employer's ATS-hosted ad served through jobindex.
// og:url points at the ATS (NOT the posting), og:site_name is the ATS brand,
// and the only occurrence of the deadline label outside the widget is inside
// a CSS comment - the exact text the old regex captured as the deadline.
const EXTERNAL_PAGE = `<!DOCTYPE html>
<html>
<head>
  <title>
	Talentech - C#-udvikler til kritiske analysel&oslash;sninger i elnettet
</title>
  <meta name="description" content="Vi s&oslash;ger en udvikler til elnettet" />
  <meta itemprop="name" content="C#-udvikler til kritiske analysel&oslash;sninger i elnettet" />
  <meta property="og:title" content="C#-udvikler til kritiske analysel&oslash;sninger i elnettet" />
  <meta property="og:site_name" content="Talentech" />
  <meta property="og:url" content="https://candidate.hr-manager.net/ApplicationInit.aspx?cid=316&amp;ProjectId=188792" />
  <style>
    /* Defines the style of the Application Due text */
    /* DK: Ansøgningsfrist                           */
    /* BOKSTAV: K                                    */
    .frist { padding-bottom: 15px; }
  </style>
</head>
<body>
  <h1>C#-udvikler til kritiske analysel&oslash;sninger i elnettet</h1>
  <p>Vil du v&aelig;re med til at udvikle og drifte de systemer, der underst&oslash;tter udbygningen af Danmarks kommende elnet? Vi arbejder i krydsfeltet mellem IT og energi.</p>
  <div class="workplacelist emptyparent"><div id="workplacelist_lang" class="rowheader">Workplace</div><div class="widget-line"></div><span class="empty">Fredericia</span><br></div>
  <div class="frist emptyparent"><div id="frist_lang" class="rowheader">Application due</div><div class="widget-line"></div><span class="empty">21-09-2026</span><br></div>
</body>
</html>`;

// The third shape, found live on 2026-09-14 (h1695245, h1696699): an Emply
// career-site ad. It has none of the anchors either branch above relies on - no
// jd-* blocks, no workplace/frist widget rows, no ld+json, no <time> - so the
// deadline lives in prose only, and og:title carries the ATS's own " I Career
// Site" suffix (a capital i, not a pipe). company and date are genuinely absent
// from the page; null is the correct answer for both, not a parser gap.
const EMPLY_PAGE = `<!DOCTYPE html>
<html lang="da">
<head>
  <title>Labtrainee til Media Lab</title>
  <meta property="og:title" content="Labtrainee til Media Lab p&#229; Erhvervsakademi K&#248;benhavn (studenterjob) I Career Site">
  <meta property="og:url" content="https://ek.career.emply.com/ad/labtrainee-til-media-lab/7wiea6/da">
  <meta property="og:description" content="Kan du lide at l&#230;re om nye digitale teknologier?">
</head>
<body>
  <h1>Labtrainee til Media Lab</h1>
  <p>Vil du v&#230;re en del af et team, der giver dine medstuderende praktisk kendskab til nye digitale teknologier? Du kommer til at arbejde p&#229; en af EKs lab lokationer med 3D-print, eye tracking og XR-udstyr.</p>
  <p>ER DU KLAR TIL EN NY UDFORDRING P&#197; EK? Ans&#248;g stillingen senest den 30. september 2026 via s&#248;g-knappen nedenfor. Vi forventer at invitere til samtaler l&#248;bende.</p>
</body>
</html>`;

const JOBANNONCE_URL = "https://www.jobindex.dk/jobannonce/";

describe("parseDetailPage - jobindex-native (jd-*) shape", () => {
  const job = parseDetailPage(NATIVE_PAGE, `${JOBANNONCE_URL}h1690934`, "h1690934");

  test("extracts the contract fields", () => {
    expect(job).toMatchObject({
      id: "h1690934",
      title: "Udvikler til Camunda/AWS",
      company: "VELLIV",
      location: "Ballerup",
      deadline: "2026-09-13",
      url: `${JOBANNONCE_URL}h1690934`,
    });
  });

  test("converts the Danish long date to ISO", () => {
    expect(job.deadline).toBe("2026-09-13");
  });

  test("extracts employment metadata and the description body", () => {
    expect(job.employmentType).toBe("Fast");
    expect(job.hours).toBe("Fuldtid");
    expect(job.description).toContain("Camunda, AWS og automatisering");
  });
});

describe("parseDetailPage - external ATS passthrough shape", () => {
  const job = parseDetailPage(EXTERNAL_PAGE, `${JOBANNONCE_URL}h1690445`, "h1690445");

  test("keeps the jobindex id and jobannonce URL, never the ATS og:url", () => {
    expect(job.id).toBe("h1690445");
    expect(job.url).toBe(`${JOBANNONCE_URL}h1690445`);
    expect(job.url).not.toContain("hr-manager.net");
  });

  test("extracts the title and never reports the ATS brand as the company", () => {
    expect(job.title).toBe("C#-udvikler til kritiske analyseløsninger i elnettet");
    expect(job.company).toBeNull();
  });

  test("extracts the workplace widget location", () => {
    expect(job.location).toBe("Fredericia");
  });

  test("finds the real deadline, not the CSS comment", () => {
    expect(job.deadline).toBe("2026-09-21");
  });

  test("description is readable body text, not a stylesheet", () => {
    expect(job.description).toContain("udbygningen af Danmarks kommende elnet");
    expect(job.description).not.toContain("padding-bottom");
  });

  test("deadline is null when only the CSS comment mentions the label", () => {
    const noDueWidget = EXTERNAL_PAGE.replace(
      /<div class="frist emptyparent">[\s\S]*?<br><\/div>/,
      "",
    );
    const parsed = parseDetailPage(noDueWidget, `${JOBANNONCE_URL}h9`, "h9");
    expect(parsed.deadline).toBeNull();
  });
});

describe("parseDetailPage - Emply career-site shape", () => {
  const job = parseDetailPage(EMPLY_PAGE, `${JOBANNONCE_URL}h1695245`, "h1695245");

  test("strips the ATS's own ' I Career Site' suffix from the title", () => {
    expect(job.title).toBe(
      "Labtrainee til Media Lab på Erhvervsakademi København (studenterjob)",
    );
    expect(job.title).not.toContain("Career Site");
  });

  test("reads the deadline out of prose: 'senest den 30. september 2026'", () => {
    expect(job.deadline).toBe("2026-09-30");
  });

  test("keeps the jobindex id and URL, never the emply.com og:url", () => {
    expect(job.id).toBe("h1695245");
    expect(job.url).toBe(`${JOBANNONCE_URL}h1695245`);
    expect(job.url).not.toContain("emply.com");
  });

  test("company and date are null because the page carries neither", () => {
    // Documented intent, not a gap: there is no company anchor and no posted
    // date anywhere on this shape. Inventing either would be worse than null -
    // the ATS brand is not the employer, and a guessed date defeats the
    // freshness check that posted_date exists for.
    expect(job.company).toBeNull();
    expect(job.date).toBeNull();
  });

  test("description is the readable ad body", () => {
    expect(job.description).toContain("eye tracking");
  });
});
