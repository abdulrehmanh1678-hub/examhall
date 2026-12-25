# ExamHall

[![CI](https://github.com/abdulrehmanh1678-hub/examhall/actions/workflows/ci.yml/badge.svg)](https://github.com/abdulrehmanh1678-hub/examhall/actions/workflows/ci.yml)

Timed online exams for schools and tutoring centres. Teachers build a paper from question banks and set it for a class. Students sit it in a browser. Most marking is automatic, and teachers mark the rest one question at a time without seeing names.

![A student's exam, laid out like an optical answer sheet, with the time left and a strip of question numbers](docs/exam.png)

## What it's careful about

**The server owns the clock.** Each student's deadline is stored when they press Start, and only a teacher can move it. Refreshing, closing the page, using another computer or changing the computer's time gives nobody an extra second. The countdown on the page is only a display, and it runs on a clock the computer's settings can't change.

**Answers survive a bad connection.** Every change is saved as it's typed. If the connection drops, answers are kept in the browser and sent when it's back, even if the page was closed in between. A retry can't overwrite something newer, and two open tabs can't silently overwrite each other.

**Late means late, but nothing vanishes.** An answer that arrives after time doesn't count. It's kept beside the paper with the time it arrived, and the teacher decides.

**Right answers stay on the server.** Until a teacher releases results, nothing sent to a student says which option is right: not the page, not the reply to a save, not even the ids of the options. Results can't go out while anyone can still sit the same paper.

![The exam page with no connection: the last answer is kept on the computer and will be sent later](docs/offline.png)

## What it does

| For teachers | For students |
| --- | --- |
| Question banks, private or shared with the school, with CSV import | One page that says what's open, coming up and finished |
| Five kinds of question: one right option, several, a number with a tolerance, short answer, written answer | Paper shuffled per student, but the same every time they open it |
| Negative marking and part marks | Answered questions fill in, like bubbles on an answer sheet |
| A live list of who's sitting, how far they are and who has lost contact | A mark to check a question again later |
| Extra time for one student or the class, before, during or after | Results with feedback, the right answers and explanations |
| Results as CSV, and figures for every question | Works on a phone and from the keyboard |

Students need no email address. A teacher pastes in a list of names and prints a slip for each one with a username and a first password.

![The live list of a class: who is sitting, how many questions they've answered and how long they have left](docs/monitor.png)

### Finding a wrong key

The figures page compares each question with how students did on the rest of the paper. When most of the strongest students agree on an option the key calls wrong, the key is usually the problem, and the page says so. Correct it once, and every paper is marked again. Marks given by hand stay.

![The figures page points out an option most of the strongest students chose and the key calls wrong](docs/wrong-key.png)

![A class's marks as a chart, and how each option was chosen](docs/statistics.png)

### Marking

Short answers that match the key are marked automatically, ignoring capitals, accents and spacing. The rest come to the teacher with identical answers grouped, so a common misspelling is marked once.

![Marking short answers without names, with identical answers grouped](docs/marking.png)

### On a phone

<img src="docs/phone.png" alt="The exam on a phone, with the question strip above the paper" width="320">

## Try it

You need Docker.

```sh
git clone https://github.com/abdulrehmanh1678-hub/examhall.git
cd examhall
printf 'SECRET_KEY=%s\nPOSTGRES_PASSWORD=%s\nSEED_DEMO=1\n' "$(openssl rand -hex 32)" "$(openssl rand -hex 32)" > .env
docker compose up --build
```

Open <http://localhost:8000> and sign in to the made-up school. Every password is `examhall-demo`.

| Username | Who |
| --- | --- |
| `aiman` | a student with an exam to sit |
| `omar` | a physics teacher, with one exam running and one with results out |
| `hina` | a biology teacher with an exam to mark |
| `salma` | the school's admin |

Without Docker, Python 3.12 or newer is enough. It uses SQLite unless `DATABASE_URL` is set.

```sh
pip install -r requirements.txt
export DEBUG=1
python manage.py migrate && python manage.py createcachetable && python manage.py seed_demo
python manage.py runserver
```

## Run it for a real school

Leave `SEED_DEMO` out, set the four lines at the end of [.env.example](.env.example) and put a proxy that handles HTTPS in front. The proxy has to set `X-Forwarded-Proto` and `X-Forwarded-For` itself, not pass on what visitors send. Then make the first account:

```sh
docker compose exec web python manage.py create_school "Oakwood School" --admin "Maha Aziz" --timezone Asia/Karachi
```

Back up the database before each exam day. It holds everything.

## How it's built

Django 6.1 and PostgreSQL, with server-made pages and two small JavaScript modules. No front-end framework and no build step.

- [`papers/questions.py`](papers/questions.py) holds the five kinds of question: checking a key, marking an answer, and the one function that decides what a student may see. It copies named fields across, so a new field stays private until someone adds it on purpose.
- [`sittings/services.py`](sittings/services.py) holds everything that changes a sitting. Each change takes a row lock first and reads the time from the server.
- [`static/js/sync.js`](static/js/sync.js) holds the queue that gets answers to the server. It knows nothing about the page, so its tests run without a browser.

A save carries the id of the tab that made it, a sequence number, and the version of the answer that tab last saw. That's enough for the server to tell four cases apart: a new answer, a repeat of one it has, an old one arriving late, and a second tab.

## Tests

```sh
pip install -r requirements-dev.txt
pytest                                      # 215 tests
npm test                                    # 15 tests of the answer queue, no packages needed
pytest -o addopts= -n 3 tests/browser       # 16 tests in Chrome, with DATABASE_URL set to PostgreSQL
BROWSER=firefox pytest -o addopts= -n 3 tests/browser     # or webkit, after "playwright install firefox webkit"
```

On every push the browser tests run in Chrome, Firefox and WebKit. WebKit is the engine inside Safari and inside nearly every browser on an iPad. This is its Linux build, so try a real iPad before a real exam: nobody has yet.

The browser tests sit real exams: they cut the connection, change the computer's clock, close the page, let the time run out and read everything the browser receives, looking for the key. The race tests start, save, hand in and mark at the same instant against PostgreSQL, and are skipped on SQLite. One list covers every address in the app and who may open it, and a new address fails the tests until it's added there.

## What it doesn't do

- It doesn't watch students. There's no webcam, no screen recording and no browser lock, so it can't stop someone looking things up on a phone. It suits exams in a room with a teacher, or ones where that's acceptable.
- Questions are text only: no pictures and no formula editor. Unicode such as m/s² and x³ works.
- A student who has lost the connection for good can't prove when they typed something. That's why late answers go to the teacher.
- An unsent answer waits in the browser's storage, where the next person at a shared computer could find it. It's removed as soon as it's sent.

## Licence

[MIT](LICENSE). The Atkinson Hyperlegible fonts are under the [SIL Open Font License](static/fonts/LICENSE-atkinson-hyperlegible.txt).
