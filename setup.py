"""Bundle CLI data files that the flat application reads next to its modules."""
from setuptools import setup
from setuptools.command.build_py import build_py


class BuildCLI(build_py):
    def run(self):
        super().run()
        for name in ("genres.json", "units.json", "confusables_skeleton.json",
                     "translation_repair_prompt.txt", "cleaning_prompt.txt",
                     "categorizer_prompt.txt"):
            self.copy_file(name, self.build_lib)


setup(cmdclass={"build_py": BuildCLI})
