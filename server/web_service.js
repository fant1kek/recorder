const express = require("express");
const multer = require("multer");
const { Pool } = require("pg");
const { parse } = require("csv-parse/sync");
const { execFile } = require("child_process");
const { promisify } = require("util");
const path = require("path");
const fs = require("fs");

const execFileAsync = promisify(execFile);
const INTERNAL_PORT = process.env.PORT || 3000;
const UPLOADS_DIR = path.join(__dirname, "uploads");

if (!fs.existsSync(UPLOADS_DIR)) {
  fs.mkdirSync(UPLOADS_DIR, { recursive: true });
}

const pool = new Pool({
  host: process.env.DB_HOST || "db",
  port: Number(process.env.DB_PORT || 5432),
  database: process.env.DB_NAME || "videos",
  user: process.env.DB_USER || "video_user",
  password: process.env.DB_PASSWORD || "video_pass",
});

async function initDb() {
  const schemaPath = path.join(__dirname, "schema.sql");
  if (fs.existsSync(schemaPath)) {
    const sql = fs.readFileSync(schemaPath, "utf-8");
    await pool.query(sql);
  }
}

function sanitizeFilename(name) {
  const cleaned = name.trim().replace(/[^a-zA-Z0-9_-]/g, "_");
  return cleaned || "video";
}

const storage = multer.diskStorage({
  destination: (req, file, cb) => cb(null, UPLOADS_DIR),
  filename: (req, file, cb) => {
    const companyName = req.body?.company_name || "unknown";
    const base = sanitizeFilename(companyName);
    if (file.fieldname === "sidecar") {
      cb(null, `${base}.webm.zoom.json`);
    } else {
      const ext = path.extname(file.originalname) || ".webm";
      cb(null, `${base}${ext}`);
    }
  },
});

const upload = multer({ storage });
const csvUpload = multer({
  storage: multer.memoryStorage(),
  fileFilter: (req, file, cb) => {
    const ext = path.extname(file.originalname).toLowerCase();
    if (ext === ".csv") {
      cb(null, true);
    } else {
      cb(new Error("Only .csv files are allowed"));
    }
  },
});
const app = express();

app.set("trust proxy", true);

async function runZoomProcessing(videoRow, baseUrl) {
  const inputPath = videoRow.file_path;
  const sidecarPath = `${inputPath}.zoom.json`;
  const parsed = path.parse(inputPath);
  const outputFilename = `${parsed.name}_zoomed${parsed.ext}`;
  const outputPath = path.join(parsed.dir, outputFilename);

  await pool.query(
    "UPDATE videos SET status = 'processing', updated_at = NOW() WHERE id = $1;",
    [videoRow.id],
  );

  await execFileAsync("python3", [
    path.join(__dirname, "apply_zoom.py"),
    "--video",
    inputPath,
    "--output",
    outputPath,
    "--sidecar",
    sidecarPath,
  ]);

  const processedUrl = `${baseUrl}/media/${outputFilename}`;
  await pool.query(
    "UPDATE videos SET processed_video_url = $1, status = 'done', updated_at = NOW() WHERE id = $2;",
    [processedUrl, videoRow.id],
  );
  return processedUrl;
}

app.post(
  "/upload",
  upload.fields([
    { name: "file", maxCount: 1 },
    { name: "sidecar", maxCount: 1 },
  ]),
  async (req, res) => {
    const companyName = req.body?.company_name;
    const videoFile = req.files?.file?.[0];

    if (!companyName || !videoFile) {
      return res
        .status(400)
        .json({ error: "Both company_name and file are required" });
    }

    const filePath = path.resolve(videoFile.path);
    const baseUrl = `${req.protocol}://${req.get("host")}`;
    const videoUrl = `${baseUrl}/media/${videoFile.filename}`;

    try {
      const upsertRes = await pool.query(
        `INSERT INTO videos (company_name, file_path, video_url, processed_video_url, status, created_at, updated_at)
        VALUES ($1, $2, $3, NULL, 'pending', NOW(), NOW())
        ON CONFLICT (company_name) DO UPDATE SET
          file_path = EXCLUDED.file_path,
          video_url = EXCLUDED.video_url,
          processed_video_url = NULL,
          status = 'pending',
          updated_at = NOW()
        RETURNING *;`,
        [companyName, filePath, videoUrl],
      );

      const row = upsertRes.rows[0];
      let processedVideoUrl = null;

      if (fs.existsSync(`${filePath}.zoom.json`)) {
        processedVideoUrl = await runZoomProcessing(row, baseUrl);
      }

      return res.status(200).json({
        id: row.id,
        company_name: companyName,
        video_url: videoUrl,
        processed_video_url: processedVideoUrl,
        status: processedVideoUrl ? "done" : "pending",
      });
    } catch (err) {
      console.error("Database error:", err);
      return res.status(500).json({ error: "Internal server error" });
    }
  },
);

app.post("/jobs/:id/process", async (req, res) => {
  const jobId = Number(req.params.id);
  if (!Number.isInteger(jobId)) {
    return res.status(400).json({ error: "Invalid job id" });
  }

  try {
    const result = await pool.query("SELECT * FROM videos WHERE id = $1;", [
      jobId,
    ]);
    if (result.rows.length === 0) {
      return res.status(404).json({ error: "Video job not found" });
    }

    const row = result.rows[0];
    const baseUrl = `${req.protocol}://${req.get("host")}`;
    const processedUrl = await runZoomProcessing(row, baseUrl);

    return res.status(200).json({
      id: row.id,
      company_name: row.company_name,
      video_url: row.video_url,
      processed_video_url: processedUrl,
      status: "done",
    });
  } catch (err) {
    console.error("Job processing error:", err);
    await pool.query(
      "UPDATE videos SET status = 'failed', updated_at = NOW() WHERE id = $1;",
      [jobId],
    );
    return res.status(500).json({ error: "Processing failed" });
  }
});

app.get("/get_video_url", async (req, res) => {
  const companyName = req.query.company_name;

  if (!companyName) {
    return res
      .status(400)
      .json({ error: "company_name query parameter is required" });
  }

  try {
    const result = await pool.query(
      "SELECT id, company_name, video_url, processed_video_url, status FROM videos WHERE company_name = $1;",
      [companyName],
    );

    if (result.rows.length === 0) {
      return res.status(404).json({ error: "Company not found" });
    }

    const row = result.rows[0];
    return res.status(200).json(row);
  } catch (err) {
    console.error("Database error:", err);
    return res.status(500).json({ error: "Internal server error" });
  }
});

app.use("/media", express.static(UPLOADS_DIR));

app.get("/videos", async (req, res) => {
  try {
    const result = await pool.query(
      "SELECT * FROM videos ORDER BY updated_at DESC;",
    );
    return res.status(200).json(result.rows);
  } catch (err) {
    console.error("Database error:", err);
    return res.status(500).json({ error: "Internal server error" });
  }
});

app.get("/upload_companies", (req, res) => {
  res.setHeader("Content-Type", "text/html; charset=utf-8");
  res.send(`<!DOCTYPE html>
    <html lang="en">
    <head>
      <meta charset="UTF-8">
      <title>Upload Companies CSV</title>
    </head>
    <body>
      <h1>Import Companies CSV</h1>
      <form action="/upload_companies" method="post" enctype="multipart/form-data">
        <input type="file" name="file" accept=".csv,text/csv" required />
        <button type="submit">Upload CSV</button>
      </form>
      <p><a href="/companies">View all companies (JSON)</a></p>
    </body>
    </html>`);
});

app.post("/upload_companies", (req, res) => {
  csvUpload.single("file")(req, res, async (uploadErr) => {
    if (uploadErr) {
      return res
        .status(400)
        .json({ error: uploadErr.message || "Only .csv files are allowed" });
    }
    if (!req.file) {
      return res.status(400).json({ error: "CSV file is required" });
    }

    try {
      const csvText = req.file.buffer.toString("utf-8");
      const records = parse(csvText, {
        columns: true,
        delimiter: ";",
        quote: '"',
        skip_empty_lines: true,
        bom: true,
        trim: true,
      });

      let imported = 0;
      let updated = 0;

      for (const row of records) {
        const companyName = row["Company Name"] || row["company_name"];
        if (!companyName) continue;

        const language = row["Language"] || null;
        const country = row["Country"] || null;
        const postcode = row["Postcode"] || null;
        const city = row["City"] || null;
        const street = row["Street"] || null;
        const houseNo = row["HouseNo"] || null;
        const web = row["Web"] || null;

        const upsertRes = await pool.query(
          `INSERT INTO companies (
            company_name, 
            language, 
            country, 
            postcode, 
            city, 
            street, 
            house_no, 
            web, 
            created_at, 
            updated_at
          )
          VALUES ($1, $2, $3, $4, $5, $6, $7, $8, NOW(), NOW())
          ON CONFLICT (company_name) DO UPDATE SET
            language = EXCLUDED.language,
            country = EXCLUDED.country,
            postcode = EXCLUDED.postcode,
            city = EXCLUDED.city,
            street = EXCLUDED.street,
            house_no = EXCLUDED.house_no,
            web = EXCLUDED.web,
            updated_at = NOW()
          RETURNING (xmax = 0) AS inserted;`,
          [
            companyName,
            language,
            country,
            postcode,
            city,
            street,
            houseNo,
            web,
          ],
        );

        if (upsertRes.rows[0]?.inserted) {
          imported += 1;
        } else {
          updated += 1;
        }
      }

      return res.status(200).json({
        imported,
        updated,
        total_rows: imported + updated,
      });
    } catch (err) {
      console.error("CSV import error:", err);
      return res.status(500).json({ error: "Failed to parse or import CSV" });
    }
  });
});

app.get("/companies", async (req, res) => {
  try {
    if (req.query.status !== undefined) {
      const statusCode = Number(req.query.status);
      if (!Number.isInteger(statusCode)) {
        return res.status(400).json({ error: "Invalid status filter" });
      }
      const result = await pool.query(
        "SELECT * FROM companies WHERE status = $1 ORDER BY id ASC;",
        [statusCode],
      );
      return res.status(200).json(result.rows);
    }

    const result = await pool.query("SELECT * FROM companies ORDER BY id ASC;");
    return res.status(200).json(result.rows);
  } catch (err) {
    console.error("Database error:", err);
    return res.status(500).json({ error: "Internal server error" });
  }
});

app.get("/companies/:company_name", async (req, res) => {
  const companyName = req.params.company_name;
  try {
    const result = await pool.query(
      "SELECT * FROM companies WHERE company_name = $1;",
      [companyName],
    );
    if (result.rows.length === 0) {
      return res.status(404).json({ error: "Company not found" });
    }
    return res.status(200).json(result.rows[0]);
  } catch (err) {
    console.error("Database error:", err);
    return res.status(500).json({ error: "Internal server error" });
  }
});

initDb()
  .then(() => {
    app.listen(INTERNAL_PORT, "127.0.0.1", () => {
      console.log(
        `Node.js backend listening internally on 127.0.0.1:${INTERNAL_PORT}`,
      );
    });
  })
  .catch((err) => {
    console.error("Failed to initialize PostgreSQL database:", err);
    process.exit(1);
  });
