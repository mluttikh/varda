"""Write the SQLAlchemy module when the package is built or installed."""

import subprocess
import sys

from hatchling.builders.hooks.plugin.interface import BuildHookInterface


class Generate(BuildHookInterface):
    """Run ``varda generate``, which knows from varda.yaml where it goes."""

    def initialize(self, version, build_data):
        """Generate before Hatch collects the files."""
        varda = [sys.executable, "-m", "varda", "generate", self.root]
        subprocess.run([*varda, "--only", "sqlalchemy"], check=True)
