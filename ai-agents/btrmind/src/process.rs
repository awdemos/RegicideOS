use anyhow::{Context, Result};
use std::process::{Output, Stdio};
use std::time::Duration;

const DEFAULT_COMMAND_TIMEOUT: Duration = Duration::from_secs(10);

pub async fn command(program: &str, args: &[&str]) -> Result<Output> {
    command_with_timeout(program, args, DEFAULT_COMMAND_TIMEOUT).await
}

pub async fn command_with_timeout(
    program: &str,
    args: &[&str],
    timeout: Duration,
) -> Result<Output> {
    let child = tokio::process::Command::new(program)
        .args(args)
        .kill_on_drop(true)
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .context("Failed to execute system command")?;

    tokio::time::timeout(timeout, child.wait_with_output())
        .await
        .with_context(|| format!("System command timed out after {timeout:?}"))?
        .context("Failed to execute system command")
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::Duration;

    #[tokio::test]
    async fn returns_process_output() {
        let output = command("sh", &["-c", "printf ok"]).await.unwrap();
        assert!(output.status.success());
        assert_eq!(output.stdout, b"ok");
    }

    #[tokio::test(flavor = "current_thread")]
    async fn tokio_timer_completes_while_child_is_blocked() {
        let child = tokio::spawn(command("sh", &["-c", "sleep 0.2"]));

        tokio::time::timeout(
            Duration::from_millis(100),
            tokio::time::sleep(Duration::from_millis(10)),
        )
        .await
        .unwrap();

        assert!(!child.is_finished());
        assert!(child.await.unwrap().unwrap().status.success());
    }

    #[tokio::test(flavor = "current_thread")]
    async fn timeout_returns_promptly_and_kills_blocked_child() {
        let started = std::time::Instant::now();
        let error = command_with_timeout("sh", &["-c", "exec sleep 5"], Duration::from_millis(50))
            .await
            .unwrap_err();

        assert!(started.elapsed() < Duration::from_secs(1));
        assert!(error
            .downcast_ref::<tokio::time::error::Elapsed>()
            .is_some());
    }

    #[tokio::test]
    async fn missing_executable_returns_downcastable_io_error() {
        let error = command("regicide-command-that-does-not-exist", &[])
            .await
            .unwrap_err();

        assert_eq!(
            error.downcast_ref::<std::io::Error>().map(|e| e.kind()),
            Some(std::io::ErrorKind::NotFound)
        );
    }
}
