# 🗄️ Database Setup Instructions

## ✅ **Created Files:**

```
scripts/
├── create_workflow_tables.py    # Python script to create all tables
├── 180medical_schema.sql        # Complete SQL schema file
└── DB_SETUP.md                  # This setup guide
```

---

## 🚀 **How to Use:**

### **Option 1: Using Python Script (Recommended)**

```bash
# Run the setup script
python scripts/create_workflow_tables.py
```

**What it does:**
- ✅ Creates all 11 database tables
- ✅ Sets up ENUM types
- ✅ Creates all necessary indexes
- ✅ Establishes foreign key relationships
- ✅ Shows success/error messages

### **Option 2: Using SQL Schema**

```bash
# Direct SQL execution
psql -h <host> -p <port> -U <user> -d <db_name> -f scripts/schema.sql
```

---

## 📊 **Tables Created:**

### **1. users**
```sql
- id (primary key)
- first_name
- last_name
- email (unique)
- hashed_password
- role (user_role enum, default: 'user')
- is_active
- created_at
- updated_at
```

### **2. templates**
```sql
- template_id (primary key)
- template_name
- template_description
- primary_medical_context
- template (JSONB)
- created_by (foreign key → users)
- updated_by (foreign key → users)
- is_deleted
- is_active
- version
- trace_id
- created_at
- updated_at
```

### **3. transaction**
```sql
- id (primary key)
- transaction_id (unique)
- started_at
- total_blocks
- total_files
- status
- created_at
- updated_at
```

### **4. transaction_block**
```sql
- id (primary key)
- transaction_id
- transaction_fk (foreign key → transaction)
- block_number
- batch_size
- created_at
```

### **5. file_info**
```sql
- id (primary key)
- user_id (foreign key → users)
- original_filename
- secure_filename
- file_path
- file_size
- mime_type
- upload_status (upload_status enum)
- template_id (foreign key → templates)
- is_archived
- is_deleted
- error_message
- created_at
- updated_at
- trace_id
- priority
- completed_at
- block_id
- document_id
- ordinal
- source
```

### **6. template_audit**
```sql
- id (primary key)
- user_id (foreign key → users)
- user_name
- template_id (foreign key → templates)
- action
- old_json
- changes
- trace_id
- created_at
- template_status
```

### **7. file_audit**
```sql
- id (primary key)
- user_id (foreign key → users)
- user_name
- user_role (user_role enum)
- file_id (foreign key → file_info)
- template_name
- action
- changes
- file_source (file_source enum)
- trace_id
- completion_timestamp
- status
- updated_at
```

### **8. password_reset_tokens**
```sql
- id (primary key)
- user_id (foreign key → users)
- token_hash
- created_at
- used_at
```

### **9. ocr_results**
```sql
- id (primary key)
- file_id (foreign key → file_info)
- page_number
- extracted_text
- confidence
- created_at
- word_coordinates
```

### **10. batch_extractions**
```sql
- id (primary key)
- file_id (foreign key → file_info)
- batch_number
- page_range
- batch_data (JSONB)
- confidence
- processing_time_ms
- created_at
```

### **11. final_results**
```sql
- id (primary key)
- file_id (unique, foreign key → file_info)
- merged_data (JSONB)
- validation_passed
- validation_errors (JSONB)
- confidence_score
- processing_time_seconds
- created_at
- updated_at
- highlighting_plan
- extraction_metadata
- highlight_coordinates
```

---

## ⚠️ **Important:**

1. **Run script BEFORE starting app** for first time
2. **Make sure `.env` has database credentials**
3. **PostgreSQL must be running**
4. **Script will NOT drop existing tables** (uses checkfirst=True)

---

## 🔧 **Workflow:**

```bash
# 1. Setup database (run once)
python scripts/create_workflow_tables.py

# 2. Start application
uvicorn app.main:app --reload

# 3. Test
curl http://localhost:8000/health
```

---

## ✅ **Changes from Before:**

**Complete Database Schema:**
- ✅ All 11 tables created
- ✅ All ENUM types defined
- ✅ All indexes created
- ✅ All foreign key relationships established
- ✅ Triggers for automatic timestamps

**Key Features:**
- ✅ Soft delete support (is_deleted, is_archived)
- ✅ Audit trails (template_audit, file_audit)
- ✅ Workflow tracking (transaction, transaction_block)
- ✅ OCR processing (ocr_results, batch_extractions)
- ✅ Final results storage (final_results)
- ✅ Template management (templates)
- ✅ User management (users)
- ✅ Security (password_reset_tokens)

---

**Ready to use!** 🚀