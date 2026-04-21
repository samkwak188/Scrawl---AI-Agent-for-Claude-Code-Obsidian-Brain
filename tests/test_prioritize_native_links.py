from nemoclaw.utils import normalize_github_repo_url, prioritize_native_followup_links


def test_normalize_github_strips_git_suffix() -> None:
    assert (
        normalize_github_repo_url("https://github.com/microsoft/BitNet.git")
        == "https://github.com/microsoft/BitNet"
    )


def test_prioritize_drops_llvm_script_when_repo_present() -> None:
    urls = [
        "https://apt.llvm.org/llvm.sh",
        "https://github.com/microsoft/BitNet",
    ]
    out = prioritize_native_followup_links(urls)
    assert out[0] == "https://github.com/microsoft/BitNet"
    assert "apt.llvm.org" not in out


def test_prioritize_keeps_script_when_no_github_repo() -> None:
    urls = ["https://apt.llvm.org/llvm.sh"]
    out = prioritize_native_followup_links(urls)
    assert "apt.llvm.org" in out[0]
