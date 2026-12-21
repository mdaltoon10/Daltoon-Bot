import crypto from 'crypto';
// Admin CRUD routes extracted from server.ts
import type { Express } from "express";
import { readSqliteDb, writeSqliteDb } from "../db/database.js";

export function registerAdminRoutes(app: Express) {

  // --- GIFT CODES API ---
  app.get("/api/gift-codes", (_req, res) => {
    const db = readSqliteDb();
    res.json(db.gift_codes || []);
  });

  app.post("/api/gift-codes", (req, res) => {
    const db = readSqliteDb();
    if (!db.gift_codes) db.gift_codes = [];
    const { code, amount, maxUsage, durationDays } = req.body;
    if (!code || !amount || maxUsage === undefined)
      return res.status(400).json({ error: "Missing fields" });

    const newCode = {
      id: crypto.randomUUID(),
      code,
      amount: parseInt(amount, 10),
      maxUsage: parseInt(maxUsage, 10),
      totalUsage: 0,
      usedBy: [],
      createdAt: new Date().toISOString(),
      durationDays: durationDays ? parseInt(durationDays, 10) : undefined,
    };
    db.gift_codes.push(newCode);
    writeSqliteDb(db);
    res.json({ success: true, item: newCode });
  });

  app.post("/api/gift-codes/delete", (req, res) => {
    const db = readSqliteDb();
    if (!db.gift_codes) db.gift_codes = [];
    db.gift_codes = db.gift_codes.filter((c: any) => c.id !== req.body.id);
    writeSqliteDb(db);
    res.json({ success: true });
  });

  // --- PROMO CODES ENDPOINTS ---
  app.post("/api/promo-codes", (req, res) => {
    try {
      const db = readSqliteDb();
      if (!db.promo_codes) db.promo_codes = [];
      const nextCode = req.body;

      const idx = db.promo_codes.findIndex(
        (p: any) => p.id === nextCode.id || p.code === nextCode.code,
      );
      if (idx >= 0) {
        db.promo_codes[idx] = nextCode;
      } else {
        db.promo_codes.push(nextCode);
      }

      writeSqliteDb(db);
      res.json({ success: true, item: nextCode });
    } catch (err: any) {
      res.status(500).json({ success: false, error: err.message });
    }
  });

  app.post("/api/promo-codes/delete", (req, res) => {
    try {
      const db = readSqliteDb();
      if (!db.promo_codes) db.promo_codes = [];
      db.promo_codes = db.promo_codes.filter((p: any) => p.id !== req.body.id);
      writeSqliteDb(db);
      res.json({ success: true });
    } catch (err: any) {
      res.status(500).json({ success: false, error: err.message });
    }
  });

  // --- Plan Categories API ---
  app.get("/api/plan-categories", (_req, res) => {
    try {
      const db = readSqliteDb();
      res.json({ success: true, categories: db.plan_categories || [] });
    } catch (error: any) {
      res.status(500).json({ success: false, error: error.message });
    }
  });

  app.post("/api/plan-categories", (req, res) => {
    try {
      const category = { ...(req.body || {}) };
      if (!category.name || !String(category.name).trim()) {
        return res.status(400).json({ success: false, error: "Category name is required" });
      }
      category.name = String(category.name).trim();
      const db = readSqliteDb();
      if (!Array.isArray(db.plan_categories)) db.plan_categories = [];

      if (category.id !== undefined && category.id !== null && String(category.id).trim() !== "") {
        const idx = db.plan_categories.findIndex(
          (c: any) => String(c.id) === String(category.id),
        );
        if (idx !== -1) {
          db.plan_categories[idx] = { ...db.plan_categories[idx], ...category };
        } else {
          db.plan_categories.push(category);
        }
      } else {
        category.id = Math.random().toString(36).substring(2, 9);
        db.plan_categories.push(category);
      }

      writeSqliteDb(db);
      res.json({ success: true, category, categories: db.plan_categories });
    } catch (error: any) {
      res.status(500).json({ success: false, error: error.message });
    }
  });

  app.post("/api/plan-categories/delete", (req, res) => {
    try {
      const { id } = req.body;
      const db = readSqliteDb();
      if (Array.isArray(db.plan_categories)) {
        db.plan_categories = db.plan_categories.filter((c: any) => String(c.id) !== String(id));
        writeSqliteDb(db);
      }
      res.json({ success: true, categories: db.plan_categories || [] });
    } catch (error: any) {
      res.status(500).json({ success: false, error: error.message });
    }
  });

  app.post("/api/plan-categories/reorder", async (req, res) => {
    try {
      const { orderedIds } = req.body;
      if (!Array.isArray(orderedIds)) {
        return res.status(400).json({ success: false, error: "Invalid payload, expected orderedIds array" });
      }
      const db = readSqliteDb();
      if (!db.plan_categories) db.plan_categories = [];

      const catsMap = new Map(db.plan_categories.map((c: any) => [c.id, c]));
      const sortedCats: any[] = [];
      orderedIds.forEach((id: string) => {
        const cat = catsMap.get(id);
        if (cat) {
          sortedCats.push(cat);
          catsMap.delete(id);
        }
      });
      catsMap.forEach((cat) => {
        sortedCats.push(cat);
      });

      db.plan_categories = sortedCats;
      writeSqliteDb(db);
      res.json({ success: true, categories: db.plan_categories });
    } catch (error: any) {
      res.status(500).json({ success: false, error: error.message });
    }
  });

  // --- Colleague Packages ---
  app.post("/api/colleague-packages/save", (req, res) => {
    const db = readSqliteDb();
    if (!db.colleague_packages) db.colleague_packages = [];
    const { id, title, price, trafficGb, category, description, minCreateGb, durationDays, serverId } = req.body;
    if (!id || !title || price === undefined || trafficGb === undefined) {
      return res.status(400).json({ error: "Missing fields" });
    }
  
    const packageObj = {
      id,
      title,
      price: Number(price),
      trafficGb: Number(trafficGb),
      durationDays: durationDays !== undefined && !isNaN(Number(durationDays)) ? Number(durationDays) : 30,
      category: category || "",
      description: description || "",
      minCreateGb: minCreateGb ? Number(minCreateGb) : 1,
      serverId: serverId || "",
    };
  
    const existingIdx = db.colleague_packages.findIndex((p) => p.id === id);
    if (existingIdx !== -1) {
      db.colleague_packages[existingIdx] = packageObj;
    } else {
      db.colleague_packages.push(packageObj);
    }
    writeSqliteDb(db);
    res.json({ success: true, colleaguePackages: db.colleague_packages });
  });
  
  app.post("/api/colleague-packages/delete", (req, res) => {
    const db = readSqliteDb();
    if (!db.colleague_packages) db.colleague_packages = [];
    db.colleague_packages = db.colleague_packages.filter(
      (p) => p.id !== req.body.id,
    );
    writeSqliteDb(db);
    res.json({ success: true, colleaguePackages: db.colleague_packages });
  });
  
  app.post("/api/colleague-packages/reorder", (req, res) => {
    try {
      const { orderedIds } = req.body;
      if (!Array.isArray(orderedIds)) {
        return res.status(400).json({ success: false, error: "Invalid payload, expected orderedIds array" });
      }
      const db = readSqliteDb();
      if (!db.colleague_packages) db.colleague_packages = [];
  
      const pkgsMap = new Map(db.colleague_packages.map((p: any) => [p.id, p]));
      const sortedPkgs: any[] = [];
      orderedIds.forEach((id: string) => {
        const pkg = pkgsMap.get(id);
        if (pkg) {
          sortedPkgs.push(pkg);
          pkgsMap.delete(id);
        }
      });
      pkgsMap.forEach((pkg) => {
        sortedPkgs.push(pkg);
      });
  
      db.colleague_packages = sortedPkgs;
      writeSqliteDb(db);
      res.json({ success: true, colleaguePackages: db.colleague_packages });
    } catch (error: any) {
      res.status(500).json({ success: false, error: error.message });
    }
  });
  
  // --- Colleague Category Endpoints ---

  // --- Colleague Categories ---
  app.get("/api/colleague-categories", (req, res) => {
    const db = readSqliteDb();
    res.json(db.colleague_categories || []);
  });
  
  app.post("/api/colleague-categories/save", (req, res) => {
    const db = readSqliteDb();
    if (!db.colleague_categories) db.colleague_categories = [];
    const { id, name, emoji } = req.body;
    if (!name) return res.status(400).json({ error: "Missing name" });
  
    const existingIdx = db.colleague_categories.findIndex((c) => c.id === id);
    if (existingIdx !== -1) {
      db.colleague_categories[existingIdx] = { id, name, emoji: emoji || "📁" };
    } else {
      db.colleague_categories.push({ id, name, emoji: emoji || "📁" });
    }
    writeSqliteDb(db);
    res.json({ success: true, colleagueCategories: db.colleague_categories });
  });
  
  app.post("/api/colleague-categories/delete", (req, res) => {
    const db = readSqliteDb();
    if (!db.colleague_categories) db.colleague_categories = [];
    db.colleague_categories = db.colleague_categories.filter(
      (c) => c.id !== req.body.id,
    );
    writeSqliteDb(db);
    res.json({ success: true, colleagueCategories: db.colleague_categories });
  });
  
  app.post("/api/colleague-categories/reorder", (req, res) => {
    try {
      const { orderedIds } = req.body;
      if (!Array.isArray(orderedIds)) {
        return res.status(400).json({ success: false, error: "Invalid payload, expected orderedIds array" });
      }
      const db = readSqliteDb();
      if (!db.colleague_categories) db.colleague_categories = [];
  
      const catsMap = new Map(db.colleague_categories.map((c: any) => [c.id, c]));
      const sortedCats: any[] = [];
      orderedIds.forEach((id: string) => {
        const cat = catsMap.get(id);
        if (cat) {
          sortedCats.push(cat);
          catsMap.delete(id);
        }
      });
      catsMap.forEach((cat) => {
        sortedCats.push(cat);
      });
  
      db.colleague_categories = sortedCats;
      writeSqliteDb(db);
      res.json({ success: true, colleagueCategories: db.colleague_categories });
    } catch (error: any) {
      res.status(500).json({ success: false, error: error.message });
    }
  });

  // --- Colleague Accounts CRUD ---
  app.post("/api/colleague-accounts/delete", (req, res) => {
    const db = readSqliteDb();
    if (!db.colleague_accounts) db.colleague_accounts = [];
    db.colleague_accounts = db.colleague_accounts.filter(
      (a) => a.id !== req.body.id,
    );
    writeSqliteDb(db);
    res.json({ success: true, colleagueAccounts: db.colleague_accounts });
  });
  
  app.post("/api/colleague-accounts/reset", (req, res) => {
    const db = readSqliteDb();
    if (!db.colleague_accounts) db.colleague_accounts = [];
  
    const accIndex = db.colleague_accounts.findIndex((a) => a.id === req.body.id);
    if (accIndex !== -1) {
      db.colleague_accounts[accIndex].username = Math.random()
        .toString(36)
        .substring(2, 10);
      db.colleague_accounts[accIndex].password = Math.random()
        .toString(36)
        .substring(2, 10);
      writeSqliteDb(db);
      res.json({ success: true, colleagueAccounts: db.colleague_accounts });
    } else {
      res.json({ success: false, error: "Account not found" });
    }
  });
  
  app.post("/api/colleague-accounts/edit", (req, res) => {
    const db = readSqliteDb();
    if (!db.colleague_accounts) db.colleague_accounts = [];
  
    const accIndex = db.colleague_accounts.findIndex((a) => a.id === req.body.id);
    if (accIndex !== -1 && req.body.trafficGb !== undefined) {
      db.colleague_accounts[accIndex].trafficGb = req.body.trafficGb;
      writeSqliteDb(db);
      res.json({ success: true, colleagueAccounts: db.colleague_accounts });
    } else {
      res.json({ success: false, error: "Account not found or missing fields" });
    }
  });
  
  app.post("/api/colleague-accounts/reset-usage", (req, res) => {
    const db = readSqliteDb();
    if (!db.colleague_accounts) db.colleague_accounts = [];
  
    const accIndex = db.colleague_accounts.findIndex((a) => a.id === req.body.id);
    if (accIndex !== -1) {
      db.colleague_accounts[accIndex].usedTrafficGb = 0;
      db.colleague_accounts[accIndex].realUsedTrafficGb = 0;
      db.colleague_accounts[accIndex].deletedTrafficGb = 0;
      db.colleague_accounts[accIndex].deletedRealTrafficGb = 0;
      writeSqliteDb(db);
      res.json({ success: true, colleagueAccounts: db.colleague_accounts });
    } else {
      res.json({ success: false, error: "Account not found" });
    }
  });

  // --- Custom Buttons ---
  app.post("/api/custom-buttons", async (req, res) => {
    try {
      const { id, text, replyText } = req.body || {};
      const cleanId = String(id || "").trim();
      const cleanText = String(text || "").trim();
      const cleanReply = String(replyText || "").trim();
      if (!cleanId || !cleanText || !cleanReply) {
        return res.status(400).json({ success: false, error: "عنوان و متن پاسخ دکمه نمی‌تواند خالی باشد." });
      }

      const db = readSqliteDb(true);
      if ((db as any)._isReadError) {
        return res.status(503).json({ success: false, error: "دیتابیس در دسترس نیست. لطفاً مجدداً تلاش کنید." });
      }
      if (!Array.isArray(db.custom_buttons)) db.custom_buttons = [];

      const nextBtn = { id: cleanId, text: cleanText, replyText: cleanReply };
      const idx = db.custom_buttons.findIndex((b: any) => String(b?.id) === cleanId);
      if (idx >= 0) {
        db.custom_buttons[idx] = nextBtn;
      } else {
        db.custom_buttons.push(nextBtn);
      }

      const saved = writeSqliteDb(db);
      if (!saved) {
        return res.status(500).json({ success: false, error: "خطا در ذخیره دکمه در دیتابیس." });
      }
      res.json({ success: true, customButtons: db.custom_buttons });
    } catch (error: any) {
      res.status(500).json({ success: false, error: error.message });
    }
  });
  
  app.post("/api/custom-buttons/delete", async (req, res) => {
    try {
      const { id } = req.body || {};
      const cleanId = String(id || "").trim();
      if (!cleanId) {
        return res.status(400).json({ success: false, error: "شناسه دکمه نامعتبر است." });
      }

      const db = readSqliteDb(true);
      if ((db as any)._isReadError) {
        return res.status(503).json({ success: false, error: "دیتابیس در دسترس نیست. لطفاً مجدداً تلاش کنید." });
      }
      if (!Array.isArray(db.custom_buttons)) db.custom_buttons = [];

      db.custom_buttons = db.custom_buttons.filter((b: any) => String(b?.id) !== cleanId);
      const saved = writeSqliteDb(db);
      if (!saved) {
        return res.status(500).json({ success: false, error: "خطا در حذف دکمه از دیتابیس." });
      }

      res.json({ success: true, customButtons: db.custom_buttons });
    } catch (error: any) {
      res.status(500).json({ success: false, error: error.message });
    }
  });

  app.post("/api/custom-buttons/reorder", async (req, res) => {
    try {
      const { buttons, order } = req.body || {};
      const db = readSqliteDb(true);
      if ((db as any)._isReadError) {
        return res.status(503).json({ success: false, error: "دیتابیس در دسترس نیست. لطفاً مجدداً تلاش کنید." });
      }
      if (!Array.isArray(db.custom_buttons)) db.custom_buttons = [];

      if (Array.isArray(buttons)) {
        const sanitized = buttons
          .filter((b: any) => b && b.id && b.text && b.replyText)
          .map((b: any) => ({
            id: String(b.id),
            text: String(b.text),
            replyText: String(b.replyText),
          }));
        db.custom_buttons = sanitized;
      } else if (Array.isArray(order)) {
        const byId = new Map(db.custom_buttons.map((b: any) => [String(b?.id), b]));
        const reordered: any[] = [];
        for (const id of order) {
          const item = byId.get(String(id));
          if (item) {
            reordered.push(item);
            byId.delete(String(id));
          }
        }
        for (const remaining of byId.values()) {
          reordered.push(remaining);
        }
        db.custom_buttons = reordered;
      } else {
        return res.status(400).json({ success: false, error: "ساختار ترتیب دکمه‌ها نامعتبر است." });
      }

      const saved = writeSqliteDb(db);
      if (!saved) {
        return res.status(500).json({ success: false, error: "خطا در ذخیره ترتیب دکمه‌ها در دیتابیس." });
      }

      res.json({ success: true, customButtons: db.custom_buttons });
    } catch (error: any) {
      res.status(500).json({ success: false, error: error.message });
    }
  });
  
  // 7. Inbounds status mapping

  app.get("/api/vpn-plans", (req, res) => {
    try {
      const db = readSqliteDb();
      res.json({ success: true, vpnPlans: db.vpn_plans || [] });
    } catch (error: any) {
      res.status(500).json({ success: false, error: error.message });
    }
  });
  
  
  app.post("/api/vpn-plans", async (req, res) => {
    try {
      const { id, name, durationDays, trafficGb, price, category, configStock } =
        req.body || {};
      const cleanName = typeof name === "string" ? name.trim() : "";
      if (!cleanName) {
        return res.status(400).json({ success: false, error: "Plan name is required" });
      }
      const parsedDays = Number(durationDays);
      const parsedTraffic = Number(trafficGb);
      const parsedPrice = Number(price);
      if (!Number.isFinite(parsedDays) || parsedDays <= 0) {
        return res.status(400).json({ success: false, error: "Invalid durationDays" });
      }
      if (!Number.isFinite(parsedTraffic) || parsedTraffic <= 0) {
        return res.status(400).json({ success: false, error: "Invalid trafficGb" });
      }
      if (!Number.isFinite(parsedPrice) || parsedPrice < 0) {
        return res.status(400).json({ success: false, error: "Invalid price" });
      }

      const db = readSqliteDb();
      if (!Array.isArray(db.vpn_plans)) db.vpn_plans = [];

      const planId = id !== undefined && id !== null && String(id).trim() !== ""
        ? id
        : "plan_" + Math.random().toString(36).substring(2, 8);
      const idx = db.vpn_plans.findIndex((p) => String(p.id) === String(planId));
      const existing = idx >= 0 ? db.vpn_plans[idx] : null;

      const nextPlan = {
        ...(existing || {}),
        id: existing ? existing.id : planId,
        name: cleanName,
        durationDays: parsedDays,
        trafficGb: parsedTraffic,
        price: parsedPrice,
        category: category !== undefined && category !== null ? String(category) : (existing?.category || ""),
        configStock: Array.isArray(configStock)
          ? configStock
          : (Array.isArray(existing?.configStock) ? existing.configStock : []),
      };

      if (idx >= 0) {
        db.vpn_plans[idx] = nextPlan;
      } else {
        db.vpn_plans.push(nextPlan);
      }

      const saved = writeSqliteDb(db);
      if (!saved) {
        return res.status(500).json({ success: false, error: "Database write failed" });
      }
      res.json({ success: true, vpnPlans: db.vpn_plans, plan: nextPlan });
    } catch (error: any) {
      res.status(500).json({ success: false, error: error.message });
    }
  });
  
  app.post("/api/vpn-plans/delete", async (req, res) => {
    try {
      const { id } = req.body;
      const db = readSqliteDb();
      if (!Array.isArray(db.vpn_plans)) db.vpn_plans = [];
  
      db.vpn_plans = db.vpn_plans.filter((p) => String(p.id) !== String(id));
      const saved = writeSqliteDb(db);
      if (!saved) {
        return res.status(500).json({ success: false, error: "Database write failed" });
      }
      res.json({ success: true, vpnPlans: db.vpn_plans });
    } catch (error: any) {
      res.status(500).json({ success: false, error: error.message });
    }
  });
  
  app.post("/api/vpn-plans/reorder", async (req, res) => {
    try {
      const { orderedIds } = req.body;
      if (!Array.isArray(orderedIds)) {
        return res.status(400).json({ success: false, error: "Invalid payload, expected orderedIds array" });
      }
      const db = readSqliteDb();
      if (!db.vpn_plans) db.vpn_plans = [];
  
      const plansMap = new Map(db.vpn_plans.map((p: any) => [p.id, p]));
      const sortedPlans: any[] = [];
      orderedIds.forEach((id: string) => {
        const plan = plansMap.get(id);
        if (plan) {
          sortedPlans.push(plan);
          plansMap.delete(id);
        }
      });
      plansMap.forEach((plan) => {
        sortedPlans.push(plan);
      });
  
      db.vpn_plans = sortedPlans;
      writeSqliteDb(db);
      res.json({ success: true, vpnPlans: db.vpn_plans });
    } catch (error: any) {
      res.status(500).json({ success: false, error: error.message });
    }
  });
  
  }