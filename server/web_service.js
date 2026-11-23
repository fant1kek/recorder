const express = require("express");
const multer = require("multer");
const { Pool } = require("pg");
const path = require("path");
const fs = require("fs");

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
  await pool.query(`
    CREATE TABLE IF NOT EXISTS videos (
      id SERIAL PRIMARY KEY,
      company_name TEXT NOT NULL UNIQUE,
      file_path TEXT NOT NULL,
      video_url TEXT NOT NULL,
      created_at TIMESTAMP NOT NULL DEFAULT NOW(),
      updated_at TIMESTAMP NOT NULL DEFAULT NOW()
    );
  `);
}

function sanitizeFilename(name) {
  const cleaned = name.trim().replace(/[^a-zA-Z0-9_-]/g, "_");
  return cleaned || "video";
}

const storage = multer.diskStorage({
  destination: (req, file, cb) => {
    cb(null, UPLOADS_DIR);
  },
  filename: (req, file, cb) => {
    const companyName = req.body?.company_name || "unknown";
    const ext = path.extname(file.originalname) || ".webm";
    cb(null, `${sanitizeFilename(companyName)}${ext}`);
  },
});

const upload = multer({ storage });
const app = express();

app.set("trust proxy", true);

app.post("/upload", upload.single("file"), async (req, res) => {
  const companyName = req.body?.company_name;

  if (!companyName || !req.file) {
    return res
      .status(400)
      .json({ error: "Both company_name and file are required" });
  }

  const filePath = path.resolve(req.file.path);
  const protocol = req.protocol;
  const host = req.get("host");
  const videoUrl = `${protocol}://${host}/media/${req.file.filename}`;

  try {
    await pool.query(
      `
      INSERT INTO videos (company_name, file_path, video_url, created_at, updated_at)
      VALUES ($1, $2, $3, NOW(), NOW())
      ON CONFLICT (company_name) DO UPDATE SET
        file_path = EXCLUDED.file_path,
        video_url = EXCLUDED.video_url,
        updated_at = NOW();
      `,
      [companyName, filePath, videoUrl],
    );

    return res.status(200).json({
      company_name: companyName,
      video_url: videoUrl,
    });
  } catch (err) {
    console.error("Database error:", err);
    return res.status(500).json({ error: "Internal server error" });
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
      "SELECT company_name, video_url FROM videos WHERE company_name = $1;",
      [companyName],
    );

    if (result.rows.length === 0) {
      return res.status(404).json({ error: "Company not found" });
    }

    return res.status(200).json({
      company_name: result.rows[0].company_name,
      video_url: result.rows[0].video_url,
    });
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
