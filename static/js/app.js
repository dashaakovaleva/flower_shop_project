document.addEventListener("DOMContentLoaded", () => {
  const sidebar = document.getElementById("sidebar");
  const toggle = document.getElementById("menuToggle");
  if (sidebar && toggle) {
    toggle.addEventListener("click", () => sidebar.classList.toggle("open"));
    document.addEventListener("click", (event) => {
      if (
        sidebar.classList.contains("open") &&
        !sidebar.contains(event.target) &&
        !toggle.contains(event.target)
      ) {
        sidebar.classList.remove("open");
      }
    });
  }

  document.querySelectorAll("[data-confirm]").forEach((element) => {
    element.addEventListener("click", (event) => {
      if (!window.confirm(element.dataset.confirm)) {
        event.preventDefault();
      }
    });
  });

  // Плавное скрытие уведомлений.
  document.querySelectorAll(".alert").forEach((alert) => {
    window.setTimeout(() => {
      alert.style.transition = "opacity .4s ease, transform .4s ease";
      alert.style.opacity = "0";
      alert.style.transform = "translateY(-6px)";
      window.setTimeout(() => alert.remove(), 450);
    }, 6500);
  });

  // Индикатор выполнения на формах, запускающих обучение.
  document.querySelectorAll("form[data-loading-form]").forEach((form) => {
    form.addEventListener("submit", () => {
      const button = form.querySelector('button[type="submit"]');
      if (button && !button.disabled) {
        button.dataset.originalText = button.textContent;
        button.disabled = true;
        button.textContent = "Запуск…";
      }
    });
  });

  // Опрос статуса фонового задания.
  const jobPanel = document.querySelector("[data-job-panel]");
  if (jobPanel && jobPanel.dataset.jobUrl) {
    const statusLabel = jobPanel.querySelector("[data-job-label]");
    const errorBox = jobPanel.querySelector("[data-job-error]");
    const poll = async () => {
      try {
        const response = await fetch(jobPanel.dataset.jobUrl, {
          headers: { Accept: "application/json" },
        });
        if (!response.ok) {
          window.setTimeout(poll, 4000);
          return;
        }
        const data = await response.json();
        if (statusLabel) statusLabel.textContent = data.status_label;
        if (data.is_finished) {
          if (data.status === "failed" && errorBox) {
            errorBox.hidden = false;
            errorBox.textContent = data.error || "Не удалось завершить обучение.";
            return;
          }
          window.setTimeout(() => window.location.reload(), 800);
          return;
        }
        window.setTimeout(poll, 3000);
      } catch (error) {
        window.setTimeout(poll, 5000);
      }
    };
    window.setTimeout(poll, 1500);
  }
});
