"""A made-up school to look around in. Every person, school and mark here is invented."""

import random
from datetime import timedelta
from unittest import mock

from django.contrib.auth.hashers import make_password
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from papers.models import Exam, Question, QuestionBank
from papers.questions import clean_spec
from papers.services import add_questions
from people.models import Classroom, School, User
from sittings import services
from sittings.models import Answer, Assignment, ExtraTime, Sitting

SCHOOL = "Riverbend Tutoring Centre"
PASSWORD = "examhall-demo"  # noqa: S105 - only ever used for the invented people below

STAFF = [
    ("Salma Idrees", "salma", User.Role.ADMIN),
    ("Omar Tariq", "omar", User.Role.TEACHER),
    ("Hina Baig", "hina", User.Role.TEACHER),
]
STUDENTS = """Aiman Rauf
Bilal Mirza
Chanda Yousaf
Danish Kamal
Eshal Zaman
Farhan Siddiqui
Ghazal Noor
Hamza Lodhi
Iqra Saleem
Junaid Akhtar
Kiran Bashir
Laiba Anwar
Mahad Rizvi
Nimra Shafiq
Osman Dar
Parisa Haroon
Qasim Butt
Rabia Naveed
Saad Mughal
Tania Aslam
Usman Waheed
Vaneeza Sheikh
Waleed Cheema
Zoya Hashmi""".splitlines()


def one(text, options, right, topic, marks=1, explanation=""):
    spec = {"options": [{"text": option, "correct": index == right} for index, option in enumerate(options)]}
    return {"kind": "single", "text": text, "spec": spec, "topic": topic, "marks": marks, "explanation": explanation}


def several(text, options, right, topic, marks=2):
    spec = {
        "options": [{"text": option, "correct": index in right} for index, option in enumerate(options)],
        "partial": True,
    }
    return {"kind": "multi", "text": text, "spec": spec, "topic": topic, "marks": marks}


def number(text, answer, unit, topic, tolerance="0", marks=2, explanation=""):
    spec = {"answer": answer, "tolerance": tolerance, "unit": unit}
    return {"kind": "numeric", "text": text, "spec": spec, "topic": topic, "marks": marks, "explanation": explanation}


def short(text, accepted, topic, marks=1):
    return {"kind": "short", "text": text, "spec": {"accepted": accepted}, "topic": topic, "marks": marks}


def written(text, guide, topic, marks=4):
    return {"kind": "written", "text": text, "spec": {"guide": guide}, "topic": topic, "marks": marks}


PHYSICS = [
    one(
        "A ball is thrown straight up. At the very top of its path, what is its acceleration?",
        ["Zero", "9.8 m/s² downwards", "9.8 m/s² upwards", "It changes direction"],
        1,
        "Motion",
        explanation="Its velocity is zero for an instant, but gravity never stops pulling on it.",
    ),
    one(
        "Which quantity is a vector?",
        ["Mass", "Temperature", "Displacement", "Energy"],
        2,
        "Motion",
        explanation="Displacement has a direction as well as a size.",
    ),
    number(
        "A car speeds up from rest to 24 m/s in 8 seconds. What is its average acceleration?",
        "3",
        "m/s²",
        "Motion",
        explanation="24 m/s ÷ 8 s = 3 m/s².",
    ),
    number(
        "A stone falls freely from rest for 1.5 s. How fast is it moving? Take g as 9.8 m/s².",
        "14.7",
        "m/s",
        "Motion",
        tolerance="0.1",
        explanation="v = gt = 9.8 × 1.5 = 14.7 m/s.",
    ),
    one(
        "A book rests on a table. Which force is the reaction pair to the book's weight?",
        [
            "The table pushing up on the book",
            "The book pulling the Earth upwards",
            "Friction from the table",
            "The book pushing down on the table",
        ],
        0,  # Wrong on purpose: the statistics page picks it out, and the key can then be corrected.
        "Forces",
        explanation="A reaction pair acts on two different bodies and is the same kind of force.",
    ),
    several(
        "Which of these increase the friction between a box and the floor?",
        ["Making the box heavier", "Polishing the floor", "Making the floor rougher", "Putting oil under the box"],
        {0, 2},
        "Forces",
    ),
    short("What is the SI unit of force?", ["newton", "newtons", "N"], "Forces"),
    number(
        "What force gives a 1200 kg car an acceleration of 2.5 m/s²?",
        "3000",
        "N",
        "Forces",
        explanation="F = ma = 1200 × 2.5 = 3000 N.",
    ),
]

BIOLOGY = [
    one(
        "Where in a plant cell does photosynthesis happen?",
        ["Nucleus", "Chloroplast", "Mitochondrion", "Vacuole"],
        1,
        "Cells",
    ),
    short("Which part of the cell releases energy from glucose?", ["mitochondria", "mitochondrion"], "Cells"),
    one(
        "Which blood vessels carry blood back to the heart?",
        ["Arteries", "Capillaries", "Veins", "Arterioles"],
        2,
        "Circulation",
    ),
    several(
        "Which of these are carried in blood plasma?",
        ["Glucose", "Urea", "Haemoglobin", "Hormones"],
        {0, 1, 3},
        "Circulation",
        marks=3,
    ),
    number("A student's heart beats 18 times in 15 seconds. What is the heart rate?", "72", "beats/min", "Circulation"),
    written(
        "Explain how the structure of a red blood cell suits the work it does.",
        "Haemoglobin carries oxygen (1). No nucleus leaves more room for it (1).\n"
        "Biconcave shape gives a large surface for its volume (1). Flexible, so it fits through capillaries (1).",
        "Circulation",
    ),
]

WRITTEN_POINTS = [
    ["It has haemoglobin, which joins with oxygen and carries it.", "Haemoglobin inside picks up oxygen in the lungs."],
    ["There's no nucleus, so more haemoglobin fits in.", "It lost its nucleus to make room."],
    [
        "It's a biconcave disc, so it has a large surface area for its volume.",
        "The dip in the middle on both sides means oxygen gets in faster.",
    ],
    ["It bends, so it can squeeze through capillaries.", "It is small and flexible enough for the narrowest vessels."],
]
WRITTEN_GUESSES = [
    "Red blood cells are red so you can see them.",
    "It is round so it can roll through the blood easily.",
    "They fight germs and also carry things around the body.",
    "Because the heart pumps them very fast.",
]
SHORT_WRONG = ["mitocondria", "Mitocondria", "mitocondria ", "nucleus", "the power house", "chloroplast"]


class Command(BaseCommand):
    help = "Fill an empty database with a made-up school. Every account's password is the same, so never use it live."

    def handle(self, *args, **options):
        if User.objects.exists():
            raise CommandError("There are already accounts here. The demo only goes into an empty database.")
        with transaction.atomic():
            self.build()
        self.stdout.write(f"{SCHOOL} is ready. Everyone's password is {PASSWORD}")
        self.stdout.write("  salma  runs the school")
        self.stdout.write("  omar   teaches physics: one exam open now, one with results out")
        self.stdout.write("  hina   teaches biology: one exam waiting to be marked")
        self.stdout.write("  aiman  is a student with an exam to sit")

    def build(self):
        rng = random.Random(7)
        now = timezone.now().replace(second=0, microsecond=0)
        password = make_password(PASSWORD)
        school = School.objects.create(name=SCHOOL, timezone="Asia/Karachi")

        def person(full_name, username, role):
            return User.objects.create(
                full_name=full_name, username=username, role=role, school=school, password=password
            )

        staff = {username: person(name, username, role) for name, username, role in STAFF}
        students = [person(name, name.split()[0].lower(), User.Role.STUDENT) for name in STUDENTS]

        physics = Classroom.objects.create(school=school, name="Physics, evening group")
        physics.teachers.add(staff["omar"])
        physics.students.add(*students)
        biology = Classroom.objects.create(school=school, name="Biology, morning group")
        biology.teachers.add(staff["hina"])
        biology.students.add(*students[:18])

        forces = self.bank(school, staff["omar"], "Motion and forces", PHYSICS, shared=True)
        cells = self.bank(school, staff["hina"], "Cells and circulation", BIOLOGY, shared=False)

        ability = {student.pk: min(0.97, max(0.2, rng.gauss(0.65, 0.18))) for student in students}

        # Finished, marked and released.
        past = self.exam(school, staff["omar"], "Motion and forces: unit test", 40, forces, penalty_percent=25)
        opened = now - timedelta(days=6, hours=3)
        sat = Assignment.objects.create(
            exam=past, classroom=physics, opens_at=opened, closes_at=opened + timedelta(hours=1)
        )
        for student in students[:-1]:
            self.sit(sat, student, ability[student.pk], opened, rng)
        for answer in self.waiting(sat):
            services.give_marks(answer, 0, staff["omar"], "")
        services.release(sat, Assignment.Release.FULL)

        # Closed, with written answers still to mark.
        recent = self.exam(school, staff["hina"], "Cells and circulation: weekly test", 30, cells)
        opened = now - timedelta(days=1, hours=2)
        marking = Assignment.objects.create(
            exam=recent, classroom=biology, opens_at=opened, closes_at=opened + timedelta(minutes=45)
        )
        for student in students[:18]:
            self.sit(marking, student, ability[student.pk], opened, rng)

        # Open now, with part of the class already busy.
        current = self.exam(
            school,
            staff["omar"],
            "Forces: practice paper",
            45,
            forces[2:],
            shuffle_questions=True,
            instructions="You may use a calculator. Take g as 9.8 m/s².",
        )
        live = Assignment.objects.create(
            exam=current,
            classroom=physics,
            opens_at=now - timedelta(minutes=20),
            closes_at=now + timedelta(hours=3),
        )
        ExtraTime.objects.create(assignment=live, student=students[4], minutes=15)
        for index, student in enumerate(students[1:12]):
            started = now - timedelta(minutes=18 - index)
            finish = index in {0, 3}
            share = 1.0 if finish else 0.35 + index * 0.06
            self.sit(live, student, ability[student.pk], started, rng, share=share, finish=finish)

        # Coming up.
        following = self.exam(school, staff["hina"], "Biology: end of term", 60, cells, penalty_percent=0)
        Assignment.objects.create(
            exam=following,
            classroom=biology,
            opens_at=now + timedelta(days=3),
            closes_at=now + timedelta(days=3, hours=2),
        )

    def bank(self, school, owner, name, questions, shared):
        bank = QuestionBank.objects.create(school=school, owner=owner, name=name, shared=shared)
        return [
            Question.objects.create(bank=bank, **{**data, "spec": clean_spec(data["kind"], data["spec"])})
            for data in questions
        ]

    def exam(self, school, owner, title, minutes, questions, **settings):
        exam = Exam.objects.create(school=school, owner=owner, title=title, duration_minutes=minutes, **settings)
        add_questions(exam, questions)
        return exam

    def sit(self, assignment, student, ability, started, rng, share=1.0, finish=True):
        """Sit an exam the way a student of this ability might, on a clock set to that day."""
        with mock.patch("sittings.clock.now", return_value=started):
            sitting = services.start(assignment, student)
        minutes = assignment.exam.duration_minutes * rng.uniform(0.45, 0.95)
        when = min(started + timedelta(minutes=minutes), timezone.now() - timedelta(seconds=rng.randint(4, 40)))
        with mock.patch("sittings.clock.now", return_value=when):
            items = [
                {
                    "question": question.pk,
                    "value": self.answer(question, ability, rng),
                    "seq": 1,
                    "base": 0,
                    "writer": "demo",
                }
                for question in assignment.exam.questions.all()
                if rng.random() < share
            ]
            services.save_answers(sitting.pk, items)
            if finish:
                services.submit(sitting.pk)
        return Sitting.objects.get(pk=sitting.pk)

    def answer(self, question, ability, rng):
        knows = rng.random() < ability
        spec = question.spec
        if rng.random() < 0.04:
            return None
        if question.kind == "single":
            right = next(option for option in spec["options"] if option["correct"])
            others = [option for option in spec["options"] if not option["correct"]]
            if "reaction pair" in question.text:
                # The key is wrong, so the students who understand the physics choose the option it calls wrong.
                return (others[0] if rng.random() < ability**1.5 * 1.3 else right)["id"]
            return (right if knows else rng.choice(others))["id"]
        if question.kind == "multi":
            keep = 0.95 if knows else 0.5
            return [o["id"] for o in spec["options"] if rng.random() < (keep if o["correct"] else 1 - keep)] or None
        if question.kind == "numeric":
            return spec["answer"] if knows else str(round(float(spec["answer"]) * rng.choice([0.5, 2, 9.8, 0.1]), 2))
        if question.kind == "short":
            if knows:
                return rng.choice([spec["accepted"][0], spec["accepted"][0].capitalize()])
            return rng.choice(SHORT_WRONG) if "cell" in question.text else rng.choice(["joule", "kg", "Newtens"])
        points = rng.sample(WRITTEN_POINTS, rng.choice([2, 3, 3, 4] if knows else [0, 1, 1]))
        return " ".join(rng.choice(point) for point in points) or rng.choice(WRITTEN_GUESSES)

    def waiting(self, assignment):
        return Answer.objects.filter(sitting__assignment=assignment, marks=None)
