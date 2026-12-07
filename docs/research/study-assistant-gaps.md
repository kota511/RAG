# Study assistant gaps: what Shu does not do yet

Date: 2026-12-06. This is research only. No code was changed.

How to read this file:
- Each claim has a link next to it.
- "not verified" means I could not open the page, or I saw only a search summary.
- Where I read the full text of a paper, the text says "full text read".

## 1. Summary: ranked gaps (7)

| # | Gap | Evidence | Why it helps the student | Build size | CV value |
|---|---|---|---|---|---|
| 1 | **Smarter review schedule.** Today the gaps are fixed (1, 3, 7, 14, 30 days). Add a per-question difficulty and an optional exam date or target retention (an FSRS-style or SM-2-style rule). | Spacing is rated high utility; the best gap depends on how long you must remember: [Dunlosky 2013](https://doi.org/10.1177/1529100612453266) (full text read), [Cepeda 2006](https://digitalcommons.usf.edu/psy_facpub/1771/). FSRS and SM-2 docs: [FSRS ABC](https://github.com/open-spaced-repetition/awesome-fsrs/wiki/ABC-of-FSRS), [SM-2](https://super-memory.com/english/ol/sm2.htm), [Anki FAQ](https://docs.ankiweb.net/faqs/what-spaced-repetition-algorithm). | Fewer wasted reviews. Hard questions come back sooner. A set exam date shapes the plan. | medium | high |
| 2 | **"Explain it back" and "why" prompts.** A mode that asks "why is this true?" or "explain in your own words", then grades it with the same grader. | Elaborative interrogation and self-explanation: moderate utility ([Dunlosky 2013](https://doi.org/10.1177/1529100612453266), full text read). NotebookLM has a "Learning Guide" chat mode ([Google blog](https://blog.google/innovation-and-ai/models-and-research/google-labs/notebooklm-student-features/)). | Builds understanding, not only recall. | small to medium | medium |
| 3 | **Confidence rating before the answer is checked, and a calibration view.** | Studying raised confidence while testing raised retention: [Roediger and Karpicke 2006](https://psychology.ecu.edu/wp-content/pv-uploads/sites/216/2019/03/Roediger-Karpicke-2006.pdf) (full text read). Feedback fixes high-confidence errors best: [Dunlosky 2013](https://doi.org/10.1177/1529100612453266) (cites Butterfield and Metcalfe 2001; that paper not opened). | Shows the student where they feel sure but are wrong. | small | medium |
| 4 | **Answer-quality evaluation.** A saved test set that scores faithfulness of answers and of quiz questions, next to the existing retrieval benchmark. | Shu's own SPEC lists "answer-quality tests" as not built: `SPEC.md`, section "Not in this version". No outside source used. | Student gets fewer wrong answers or bad questions. | medium | high |
| 5 | **Daily review limit and a retention target.** Cap the daily queue and let the student pick how much to review. | Anki has daily limits and a desired-retention setting: [Anki manual](https://docs.ankiweb.net/deck-options.html). | A big backlog after a break does not scare the student off. | small | low to medium |
| 6 | **Mixed practice session.** A quiz or review mode that deliberately mixes topics and sources. | Interleaving: moderate utility ([Dunlosky 2013](https://doi.org/10.1177/1529100612453266), full text read). Strongest evidence is for maths problems. | Helps the student choose the right idea for each question. | small | low |
| 7 | **Short flashcard format and Anki export.** Quick term and definition cards from the same source, and a file export. | NotebookLM, RemNote, and StudyFetch offer flashcards ([NotebookLM Help](https://support.google.com/notebooklm/answer/16206563?hl=en), [RemNote](https://www.remnote.com/), [StudyFetch](https://www.studyfetch.com/)). | Fast review on a phone. Cards can move to a tool the student already uses. | small to medium | low |

Why this order. Gaps 1 and 2 are the two with the strongest learning-science link and real student value. Gap 1 and gap 4 give the most CV value, because both can be measured with numbers (a simulation, an evaluation score). Gaps 5 to 7 are small and cheap.

## 2. Learning science: details

### 2.1 Dunlosky et al. 2013 (the review)
- Source: Dunlosky, Rawson, Marsh, Nathan, Willingham, "Improving Students' Learning With Effective Learning Techniques", Psychological Science in the Public Interest 14(1). [DOI link](https://doi.org/10.1177/1529100612453266). The publisher page returned 403. I read the full text from a copy: [gwern.net copy](https://gwern.net/doc/psychology/spaced-repetition/2013-dunlosky.pdf). The APS summary page confirms the high and low ratings: [APS page](https://www.psychologicalscience.org/publications/journals/pspi/learning-techniques.html).
- High utility: practice testing, distributed practice.
- Moderate utility: elaborative interrogation, self-explanation, interleaved practice.
- Low utility: summarization, highlighting, keyword mnemonic, imagery for text, rereading.
- Shu: it covers both high-utility items (quizzes and spaced review). It does not cover the moderate ones except in part.

### 2.2 Retrieval practice / testing effect
- Source: [Roediger and Karpicke 2006](https://psychology.ecu.edu/wp-content/pv-uploads/sites/216/2019/03/Roediger-Karpicke-2006.pdf) (full text read).
- After 5 minutes, restudy gave better recall. After 2 days and 1 week, testing gave better recall. Restudy raised confidence more.
- Dunlosky says testing beats unguided restudy in most studies ([same review](https://doi.org/10.1177/1529100612453266)).
- Shu: done. Quizzes with graded free-text answers are retrieval practice. Not done: confidence rating (gap 3).

### 2.3 Spaced repetition scheduling
- Spacing research: Cepeda et al. 2006 combined 839 assessments from 317 experiments. The best gap grows as the time until the test grows. [USF page](https://digitalcommons.usf.edu/psy_facpub/1771/) (abstract read).
- SM-2: first gaps are 1 day and 6 days. Later gaps are the last gap times a per-item factor (starts at 2.5, never below 1.3). Grades 0 to 5. A grade below 3 restarts the gaps. [SM-2 page](https://super-memory.com/english/ol/sm2.htm).
- FSRS: models retrievability (chance of recall now), stability, and difficulty. You set a desired retention. The wiki says FSRS may need 20 to 30 percent fewer reviews, but it warns the figure comes from very old simulations. [ABC of FSRS](https://github.com/open-spaced-repetition/awesome-fsrs/wiki/ABC-of-FSRS). Latest algorithm page (FSRS-7, 34 parameters): [The Algorithm](https://github.com/open-spaced-repetition/awesome-fsrs/wiki/The-Algorithm).
- Anki: offers an SM-2 based scheduler and FSRS. Its docs claim FSRS needs fewer reviews, and give no data on that page. [Anki FAQ](https://docs.ankiweb.net/faqs/what-spaced-repetition-algorithm). Default desired retention 90 percent; the optimizer needs several hundred reviews. [Anki manual](https://docs.ankiweb.net/deck-options.html).
- Shu: has a fixed ladder (wrong = now, partly right = 1 day, then 3, 7, 14, 30 days for correct streaks). Source: `SPEC.md` section 21. It has three score levels, no per-question difficulty, and no exam date. This is the main gap (gap 1).
- Note for the build: FSRS needs many reviews per user to tune. A single student will have few. The default parameters, or a simpler SM-2 style rule, may fit better. I did not check library options: not verified.

### 2.4 Interleaving
- Source: Dunlosky rates it moderate. The literature is small and has some null results ([review](https://doi.org/10.1177/1529100612453266), full text read).
- Rohrer and Taylor 2007: mixed maths problems beat grouped ones. [Paper record](https://digitalcommons.usf.edu/psy_facpub/1767/) (search summary only; the exact scores I saw came from a secondary page: not verified).
- Kornell and Bjork 2008: mixing helped learning of categories while learners believed grouping was better. [PubMed](https://pubmed.ncbi.nlm.nih.gov/18578849/) (page blocked by a cookie wall; search summary only: not verified).
- Shu: partly. The "Whole source" quiz mode spreads questions over the source (`SPEC.md` 20.2), and the due list mixes sources by overdue time. There is no deliberate "mixed topics" mode.

### 2.5 Elaborative interrogation / self-explanation
- Elaborative interrogation means answering "why" for a fact. Dunlosky: moderate utility. Effects are weaker when prompts are rare and for longer texts ([review](https://doi.org/10.1177/1529100612453266), full text read).
- Pressley et al. 1987: self-made explanations gave much larger gains than given ones. [WUSTL record](https://profiles.wustl.edu/en/publications/generation-and-precision-of-elaboration-effects-on-intentional-an/) (search summary only: not verified).
- Chi et al. 1994: prompted students gained more than a read-twice group (14 vs 10 eighth-graders). [ASU page](https://education.asu.edu/lcl/publications/chi-m-t-h-de-leeuw-n-chiu-m-h-lavancher-c-1994-eliciting-self-explanations) (search summary only: not verified). Dunlosky notes self-explanation is not yet well tested in real classes.
- Shu: not done. Quiz questions are recall style. See gap 2.

### 2.6 Feedback timing
- Dunlosky: practice testing with feedback beats testing alone. Feedback guards against the student learning a wrong choice. Delayed feedback worked as well as immediate feedback, and in one study better (Metcalfe et al. 2009, cited in the review; that paper not opened). [Review](https://doi.org/10.1177/1529100612453266), full text read.
- Butler and Roediger 2008: feedback after a multiple-choice test removed the harm from wrong choices. [PubMed](https://pubmed.ncbi.nlm.nih.gov/18491500/) (search summary only: not verified). A children's study reports the same: [Marsh et al. 2012 on PMC](https://pmc.ncbi.nlm.nih.gov/articles/PMC3700528) (abstract read).
- Shu: done. Each graded answer shows feedback, missing points, and the source passage with the quote marked (`SPEC.md` 6.1, 23.8). Immediate feedback is fine per the evidence. Delayed feedback is not needed.

## 3. Products: details (first-party pages only)

### 3.1 NotebookLM (Google)
- Studio outputs: notes, audio overviews, video overviews, mind maps, reports (study guide, briefing, FAQ), data tables, flashcards or quizzes, slide decks, infographics. [Help page](https://support.google.com/notebooklm/answer/16206563?hl=en). Note: the help site now names the product "Gemini Notebook" (seen in search results).
- Flashcards and quizzes with topic, difficulty, and count settings; explain with citations. [Google blog, Nov 2025](https://blog.google/innovation-and-ai/models-and-research/google-labs/notebooklm-app-quizzes-flashcards/). A search summary also says the mobile app has "Got it" and "Missed it" marks and retake of missed cards: not verified (not in the blog page I opened).
- Learning Guide chat mode asks open questions and breaks problems into steps. Also: ready-made OpenStax notebooks, audio overview formats (Brief, Critique, Debate), class tools for teachers. [Google blog, Sep 2025](https://blog.google/innovation-and-ai/models-and-research/google-labs/notebooklm-student-features/).
- Shu lacks: flashcards, mind maps, audio and video overviews, study-guide reports, a Socratic chat mode, shared sets. NotebookLM pages I read do not mention spaced repetition: not verified for the whole product.

### 3.2 Anki
- Two schedulers: an SM-2 based one and FSRS. [FAQ](https://docs.ankiweb.net/faqs/what-spaced-repetition-algorithm).
- Four answer buttons (Again, Hard, Good, Easy). Each shows the next gap. The manual says Good should be used about 80 to 95 percent of the time. [Studying](https://docs.ankiweb.net/studying.html).
- Deck options: daily new and review limits, burying of sibling cards, "Easy Days" to lower load on chosen weekdays, an FSRS optimizer, and a "Help Me Decide" simulator for retention. [Deck options](https://docs.ankiweb.net/deck-options.html).
- Shu lacks: learner self-rating of recall, per-item difficulty, daily limits, a retention target.
- Leeches and image occlusion: not in the pages I read: not verified.

### 3.3 RemNote
- Claims on its home page: flashcards made by AI from notes, PDFs, slides, and YouTube (with image occlusion); spaced repetition; AI quizzes with AI grading; AI tutor; PDF chat and annotation; lecture recorder; **Exam Scheduler** (set the exam date, get daily tasks); mastery by topic. [RemNote](https://www.remnote.com/).
- Shu lacks: exam scheduler, flashcards, lecture recording, notes. Shu already has AI quizzes with AI grading, PDF chat, YouTube input, and per-topic progress.

### 3.4 StudyFetch
- Claims: AI tutor, study plan with milestones and a cram mode, flashcards, quizzes, practice tests with citations, notes, live lecture, roleplay, games, audio recaps. The page does not mention spaced repetition. [StudyFetch](https://www.studyfetch.com/).
- Shu lacks: study plan, roleplay, games, live lecture. Shu already has cited quiz questions.

### 3.5 Quizlet
- The Quizlet pages returned 403 when I fetched them. The facts below come from search-result summaries only: not verified.
- Learn mode: adaptive; cards move to "familiar" then "known well" after two right answers; mixed question types. [Learn page](https://quizlet.com/gb/features/learn), [beginner guide](https://quizlet.com/blog/a-beginners-guide-to-quizlet).
- Spaced repetition with ratings Repeat, Hard, Okay, Easy. [Help article](https://help.quizlet.com/hc/en-us/articles/48324742264077-Studying-with-Spaced-Repetition).
- Study paths need a paid plan. [Help article](https://help.quizlet.com/hc/en-us/articles/360048314692-Setting-up-a-study-path).

## 4. Already done in Shu (do not rebuild)

From `README.md` and `SPEC.md`:
- Upload of PDF, web link, YouTube transcript (SPEC 2 to 4).
- Grounded answers with checked citations and a click-to-source PDF viewer; the quote is marked inside the passage (SPEC 18, 23.8).
- Hybrid search plus re-ranker, with measured benchmarks (README; SPEC 22).
- Chat memory and follow-up rewrite (SPEC 17, 22.3).
- Practice testing: quizzes with 4 modes (whole source, not done yet, weak spots, one topic) and graded free-text answers with feedback and missing points (SPEC 5, 6, 20, 23.2).
- Feedback after every answer, with the source (SPEC 6, 23).
- Topics per source and progress per source (SPEC 19).
- Spaced review ("Due now", "All answered") with a fixed ladder (SPEC 21, 23.10).
- Grader evaluation (SPEC 11) and retrieval benchmarks (README).

## 5. Not verified

- Quizlet: all facts (pages returned 403; search summaries only).
- Rohrer and Taylor 2007: exact scores (secondary page only). The finding that mixing beats grouping is also in the Dunlosky text I read.
- Kornell and Bjork 2008, Pressley 1987, Chi 1994, Butler and Roediger 2008: search summaries only. The PubMed and some PDF pages did not open as text.
- NotebookLM "Got it / Missed it" marks and "retake missed": search summary only.
- Metcalfe 2009 and Butterfield and Metcalfe 2001: cited by Dunlosky; I did not open them.
- The Dunlosky ratings come from a mirror copy (gwern.net) because the publisher page returned 403. The APS page confirms the high and low groups.
- FSRS "20 to 30 percent fewer reviews": the wiki itself says the figure is old and uncertain.
- Whether a ready FSRS library exists for Python: not checked.
- Anki leeches and image occlusion: not in pages I read.
- Gap 4 (answer-quality evaluation) has no outside source; it rests on Shu's own SPEC.
