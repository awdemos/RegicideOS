from pathlib import Path


def test_periodic_model_save_supports_declared_rust_170():
    learning_path = (
        Path(__file__).parents[3] / "ai-agents" / "btrmind" / "src" / "learning.rs"
    )
    production_source = learning_path.read_text().split("#[cfg(test)]", 1)[0]

    assert "self.step_count % 100 == 0" in production_source
    assert ".is_multiple_of(" not in production_source
