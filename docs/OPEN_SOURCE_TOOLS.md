# Approved open-source tools and uses for kirimasim-formal-native

[日本語](OPEN_SOURCE_TOOLS.ja.md) · [README](../README.md) · [AI policy](../AI_POLICY.md)

Record the method, assumptions and depth for every verdict. Distinguish a bounded search with no counterexample from a successful induction proof.

The table distinguishes minimum requirements (≥), pinned versions and examples of tested configurations. Use each tool only for the purpose shown.

| Tool | Approved use | Conditions and limits | Evidence |
| --- | --- | --- | --- |
| slang | Elaborate the input design and check the supported language subset. | Use the pinned revision. Report unsupported constructs separately from property failures. | [CMakeLists.txt](../CMakeLists.txt) · [README](../README.md) |
| Z3 | Solve constraints for the selected checking method. | Record solver revision, limits and answer. An unknown result leaves the property undecided. | [Reference](reference.md) · [CMakeLists.txt](../CMakeLists.txt) |
| kirimasim-formal-tests, kirimasim | Run shared regressions and replay counterexamples. | Compare with independently derived expectations and retain the original trace. | [README](../README.md) |
| CMake ≥ 3.28, Ninja, GCC / Clang, CTest, Python ≥ 3.12 | Build and run native tests. | Use a C++23 compiler. The CI compiler versions are examples of tested configurations. | [README](../README.md) · [native.yml](../.github/workflows/native.yml) |

## Other uses and source access

For an unlisted tool or a different use, [ask the maintainers](https://github.com/kurochan001/kirimasim-formal-native/issues/new/choose) first. Include the name, version, purpose and proposed evidence. Prior use in CI does not qualify a result as an expected value.

Running a tool grants no permission to inspect or port its source. Keep GPL or LGPL source out of implementation sessions. Follow the [commercial EDA restrictions and approval process](../AI_POLICY.md).
