from setuptools import setup


setup(
    name="chatjson",
    version="0.1.0",
    description="ChatJSON to Markdown converter with GUI and CLI entry points.",
    py_modules=["chatjson2md_v8_6_gui", "chatjson2md_v8_6_patched"],
    entry_points={
        "console_scripts": [
            "chatjson-gui=chatjson2md_v8_6_gui:main",
            "chatjson-cli=chatjson2md_v8_6_patched:main",
        ]
    },
)
