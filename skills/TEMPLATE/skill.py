"""TEMPLATE skill — copy this file alongside manifest.yaml and Dockerfile
into skills/<your-skill-name>/, then edit SYSTEM_PROMPT below."""

SYSTEM_PROMPT = (
    "Replace this with the instructions/context this skill should add to "
    "Jarvis's prompt when triggered."
)


def self_test() -> None:
    """Runs inside the Docker sandbox at install time (see sandbox.py).
    Raise/exit non-zero here to fail validation and keep the skill from
    loading."""
    assert SYSTEM_PROMPT, "SYSTEM_PROMPT must not be empty"
    print("TEMPLATE: self-test OK")


if __name__ == "__main__":
    import sys

    if "--self-test" in sys.argv:
        self_test()
    else:
        print(SYSTEM_PROMPT)
