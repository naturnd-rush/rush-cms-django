from django.db import migrations

# Starter synonym groups for spreadsheet database search, drawn from the
# vocabulary of the youth programs data (its program categories, and the
# services and audiences its rows describe). A synonym also matches longer
# words that start with it ("rent" finds "rental", "renter"), so short words
# that would start unrelated words are left out (e.g. "art", "bus", "trans",
# "work").
SYNONYM_GROUPS = [
    # Money and income support
    "money, financial, finance, funding, income, cash, budgeting",
    "taxes, tax filing, tax return, income tax",
    "free, no cost, no charge, free of charge",
    # Housing
    "housing, rent, rental, tenancy, tenant, accommodation, apartment",
    "homeless, homelessness, unhoused, shelter",
    # Work and learning
    "employment, jobs, career, hiring, work experience, job search, resume",
    "education, school, schooling, students, tutoring, literacy",
    "training, workshops, courses, classes",
    "mentoring, mentorship, mentor, coaching",
    # Food
    "food, meals, groceries, food bank, pantry, hunger, nutrition",
    # Health and wellness
    "counselling, counseling, counsellor, counselor, therapy, psychotherapy",
    "mental health, wellness, wellbeing, well-being, emotional",
    "anxiety, stress, worry, panic",
    "depression, sadness, low mood",
    "medical, doctor, nurse, clinic, primary care, health care",
    "sexual health, contraception, birth control, sti testing",
    "pregnancy, pregnant, prenatal, midwifery, maternity",
    "substance use, drugs, alcohol, addiction, detox, harm reduction",
    "grief, bereavement, loss, mourning",
    "disability, disabilities, special needs, support needs",
    # Safety and crisis
    "crisis, emergency, distress, urgent, suicide",
    "abuse, violence, assault, domestic violence",
    "victims, survivors",
    "legal, law, lawyer, court, justice",
    # Who programs are for
    "youth, teens, teenagers, adolescents, young people",
    "children, kids, child, babies, infants, toddlers",
    "parents, parenting, caregivers, guardians, guardianship",
    "indigenous, aboriginal, first nations, metis, inuit, native",
    "2slgbtqia, lgbtq, queer, transgender, gender diverse, non-binary, two-spirit",
    "newcomers, immigrants, refugees",
    # How programs are offered
    "recreation, sports, activities, games, outings",
    "online, virtual, remote, video",
    "phone, telephone, hotline, helpline",
    "drop-in, drop in, walk-in, walk in",
    "transportation, transit, bus pass",
]


def add_synonyms(apps, schema_editor):
    SearchTermSynonyms = apps.get_model("rush", "SearchTermSynonyms")
    existing = {terms.casefold() for terms in SearchTermSynonyms.objects.values_list("terms", flat=True)}
    SearchTermSynonyms.objects.bulk_create(
        SearchTermSynonyms(terms=terms) for terms in SYNONYM_GROUPS if terms.casefold() not in existing
    )


def remove_synonyms(apps, schema_editor):
    SearchTermSynonyms = apps.get_model("rush", "SearchTermSynonyms")
    SearchTermSynonyms.objects.filter(terms__in=SYNONYM_GROUPS).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("rush", "0140_searchtermsynonyms"),
    ]

    operations = [
        migrations.RunPython(add_synonyms, remove_synonyms),
    ]
