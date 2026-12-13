import json
import sys

from minisweagent.environments.local import LocalEnvironment


def test_exact_argument_vector_survives_spaces_and_shell_metacharacters(tmp_path):
    folder = tmp_path / "public test suite"
    folder.mkdir()
    script = folder / "report args.py"
    script.write_text("import json, sys\nprint(json.dumps(sys.argv[1:]))\n")
    args = ["a b", "x & echo other", "$HOME", "Unicode-中文", "", "test::C::test_one[param]"]
    env = LocalEnvironment(cwd=str(folder))
    result = env.execute({"command": [sys.executable, script.name, *args]})
    assert result["returncode"] == 0 and json.loads(result["output"]) == args
    assert env.execute({"command": "echo ordinary"})["output"].strip() == "ordinary"
