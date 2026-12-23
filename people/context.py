SECTIONS = {
    "teaching": "home",
    "set": "home",
    "scripts": "home",
    "my-exams": "home",
    "sitting": "home",
    "exams": "exams",
    "banks": "banks",
    "classes": "classes",
    "staff": "staff",
}


def section(request):
    """Which item of the main menu the current page belongs to."""
    return {"section": SECTIONS.get(request.path.strip("/").split("/")[0], "")}
