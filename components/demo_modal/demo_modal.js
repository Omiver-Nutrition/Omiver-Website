(function () {
    document.addEventListener("click", (event) => {
        const modal = document.getElementById("modal");
        if (!modal) return;

        if (event.target && event.target.closest && event.target.closest(".DEMO-ACTION")) {
            modal.style.display = "block";
            return;
        }

        if (
            event.target === modal ||
            (event.target && event.target.closest && event.target.closest("#close-modal-btn"))
        ) {
            modal.style.display = "none";
        }
    });

    document.addEventListener("keydown", (event) => {
        if (event.key === "Escape") {
            const modal = document.getElementById("modal");
            if (modal) modal.style.display = "none";
        }
    });
})();
