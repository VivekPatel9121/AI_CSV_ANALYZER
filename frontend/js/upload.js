/* Upload: file input, drag & drop, progress, and demo dataset creation. */
(function () {
  "use strict";

  var dropzone = null;
  var fileInput = null;
  var progressWrap = null;
  var progressBar = null;
  var statusText = null;

  function init() {
    dropzone = document.getElementById("dropzone");
    fileInput = document.getElementById("file-input");
    progressWrap = document.getElementById("upload-progress");
    progressBar = document.getElementById("upload-progress-bar");
    statusText = document.getElementById("upload-status-text");

    fileInput.addEventListener("click", function (event) {
      if (!requireUploadAccess()) {
        event.preventDefault();
        fileInput.value = "";
      }
    });

    fileInput.addEventListener("change", function () {
      if (fileInput.files.length) uploadFiles(Array.from(fileInput.files));
    });

    ["dragenter", "dragover"].forEach(function (evt) {
      dropzone.addEventListener(evt, function (e) {
        e.preventDefault();
        dropzone.classList.add("drag");
      });
    });
    ["dragleave", "drop"].forEach(function (evt) {
      dropzone.addEventListener(evt, function (e) {
        e.preventDefault();
        dropzone.classList.remove("drag");
      });
    });
    dropzone.addEventListener("drop", function (e) {
      if (e.dataTransfer.files.length) uploadFiles(Array.from(e.dataTransfer.files));
    });
  }

  function requireUploadAccess() {
    return !!(window.App.accounts && window.App.accounts.requireSignIn && window.App.accounts.requireSignIn("upload"));
  }

  function setProgress(pct, text) {
    progressWrap.hidden = false;
    progressBar.style.width = pct + "%";
    if (text) statusText.textContent = text;
  }

  function uploadFiles(files) {
    if (!requireUploadAccess()) return;
    var csvFiles = files.filter(function (f) {
      return /\.(csv|tsv|txt)$/i.test(f.name);
    });
    if (!csvFiles.length) {
      window.App.toast("Unsupported file type. Please upload CSV files.", "error");
      return;
    }
    if (csvFiles.length === 1) {
      uploadFile(csvFiles[0]);
      return;
    }
    var idx = 0;
    var lastDataset = null;
    var successfulUploads = 0;
    var failures = [];
    function uploadNext() {
      if (idx >= csvFiles.length) {
        setProgress(100, "Preparing visualizations…");
        if (!lastDataset) {
          progressWrap.hidden = true;
          fileInput.value = "";
          window.App.toast("No files were uploaded. " + failures.join("; "), "error");
          return;
        }
        var successMessage = failures.length
          ? "Uploaded " + successfulUploads + " of " + csvFiles.length + " files successfully."
          : "All " + csvFiles.length + " files uploaded successfully.";
        activateDataset(lastDataset, successMessage)
          .then(function () {
            progressWrap.hidden = true;
            progressBar.style.width = "0%";
            fileInput.value = "";
            if (failures.length) {
              window.App.toast("Some files could not be uploaded: " + failures.join("; "), "error");
            }
          })
          .catch(function (err) {
            progressWrap.hidden = true;
            fileInput.value = "";
            window.App.toast(err.message || "Could not load the uploaded dataset.", "error");
          });
        return;
      }
      var file = csvFiles[idx];
      var pct = Math.round(((idx) / csvFiles.length) * 100);
      setProgress(pct, "Uploading " + (idx + 1) + " of " + csvFiles.length + ": " + file.name + "\u2026");
      uploadSingleFile(file).then(function (data) {
        lastDataset = data.dataset;
        successfulUploads++;
        idx++;
        uploadNext();
      }).catch(function (err) {
        failures.push(file.name + ": " + (err.message || "Upload failed."));
        idx++;
        uploadNext();
      });
    }
    uploadNext();
  }

  function uploadSingleFile(file) {
    var form = new FormData();
    form.append("file", file, file.name);
    return window.App.api.request("/api/datasets/upload", { method: "POST", body: form });
  }

  function uploadFile(file) {
    if (!requireUploadAccess()) return;
    var isCsv = /\.(csv|tsv|txt)$/i.test(file.name);
    if (!isCsv) {
      window.App.toast("Unsupported file type. Please upload a CSV file.", "error");
      return;
    }
    setProgress(8, "Uploading " + file.name + "\u2026");

    uploadSingleFile(file)
      .then(function (data) {
        setProgress(100, "Preparing visualizations…");
        return data.dataset;
      })
      .then(function (dataset) {
        return activateDataset(dataset, "Dataset uploaded and analyzed successfully.");
      })
      .then(function () {
        progressWrap.hidden = true;
        progressBar.style.width = "0%";
        fileInput.value = "";
      })
      .catch(function (err) {
        progressWrap.hidden = true;
        fileInput.value = "";
        window.App.toast(err.message || "Upload failed.", "error");
      });
  }

  function activateDataset(dataset, successMessage) {
    return window.App.dashboard.load(dataset.id).then(function (loaded) {
      if (!loaded) return false;
      if (window.App.chat && window.App.chat.resetForNewDataset) {
        window.App.chat.resetForNewDataset(dataset.id);
      }
      var visualizationHash = "#dashboard/visualizations";
      if (window.location.hash === visualizationHash) {
        window.App.route();
      } else {
        window.location.hash = visualizationHash;
      }
      window.App.toast(successMessage, "success");
      return true;
    });
  }

  function createDemo() {
    if (!requireUploadAccess()) return;
    window.App.toast("Creating demo dataset\u2026", "info");
    window.App.showLoading();
    window.App.api.post("/api/datasets/demo", {})
      .then(function (data) {
        return window.App.dashboard.load(data.dataset.id).then(function (loaded) {
          if (!loaded) return;
          if (window.App.chat && window.App.chat.resetForNewDataset) {
            window.App.chat.resetForNewDataset(data.dataset.id);
          }
          window.App.toast("Demo dataset created. It is clearly labeled and separate from your uploads.", "success");
          window.location.hash = "#dashboard/overview";
        });
      })
      .catch(function (err) {
        window.App.toast(err.message, "error");
      })
      .finally(function () {
        window.App.hideLoading();
      });
  }

  document.addEventListener("DOMContentLoaded", init);

  window.App = window.App || {};
  window.App.upload = {
    uploadFile: uploadFile,
    uploadFiles: uploadFiles,
    createDemo: createDemo,
    setProgress: setProgress
  };
})();
