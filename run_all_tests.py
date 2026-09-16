"""run_all_tests.py — one-command test runner for BrainaryMAS.
Usage:
  python run_all_tests.py          # run all tests
  python run_all_tests.py --quick  # skip slow tests (LLM)
"""
import subprocess, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent

TESTS = [
    ("test_memory", "Memory system (8 tests)"),
    ("test_quest_system", "Quest system (2 tests)"),
    ("test_collaboration_kernel", "Collaboration kernel (1 test)"),
    ("test_experiment4", "Experiment 4 suite"),
]

def run(cmd, label):
    print(f"  [{label}]", end=" ", flush=True)
    r = subprocess.run([sys.executable, "-m", "tests." + cmd],
                       cwd=str(ROOT), capture_output=True, text=True)
    ok = r.returncode == 0 and "FAIL" not in r.stdout and "Traceback" not in r.stdout
    status = "PASS" if ok else "FAIL"
    print(status)
    if not ok:
        for line in r.stderr.split("\n")[-3:]:
            if line.strip():
                print(f"    {line.strip()[:100]}")
    return ok

t0 = time.perf_counter()
print("=" * 50)
print("  BrainaryMAS Test Suite")
print("=" * 50)

total, passed = 0, 0
for cmd, label in TESTS:
    total += 1
    if run(cmd, label):
        passed += 1

# Quick mode skips LLM tests
quick = "--quick" in sys.argv
if not quick:
    total += 1
    if run("test_llm_integration", "LLM integration (needs Ollama)"):
        passed += 1

# Additional checks
print()
print("  Checks:")
total += 3
for check, label in [
    (subprocess.run([sys.executable, "main.py", "--auto"], capture_output=True).returncode == 0, "Auto demo"),
    (subprocess.run([sys.executable, "main.py", "--experiment"], capture_output=True).returncode == 0, "AB experiment"),
    (subprocess.run([sys.executable, "main.py", "--experiment3"], capture_output=True).returncode == 0, "Experiment 3"),
]:
    status = "PASS" if check else "FAIL"
    print(f"  [{label}] {status}")
    if check:
        passed += 1

elapsed = time.perf_counter() - t0
print()
print(f"  Result: {passed}/{total} passed ({elapsed:.1f}s)")
