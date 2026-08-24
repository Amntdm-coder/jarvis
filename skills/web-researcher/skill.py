"""web-researcher skill — reminds Jarvis it can use its WebSearch/WebFetch
tools for questions needing current information the base model can't know."""

SYSTEM_PROMPT = (
    "Tu as accès à des outils de recherche web (WebSearch, WebFetch). "
    "Si la question porte sur une actualité récente, un prix en temps réel, "
    "ou toute information qui pourrait avoir changé après ta date de "
    "connaissance, utilise ces outils avant de répondre plutôt que de "
    "deviner ou de dire que tu ne sais pas."
)


def self_test() -> None:
    assert SYSTEM_PROMPT, "SYSTEM_PROMPT must not be empty"
    print("web-researcher: self-test OK")


if __name__ == "__main__":
    import sys

    if "--self-test" in sys.argv:
        self_test()
    else:
        print(SYSTEM_PROMPT)
