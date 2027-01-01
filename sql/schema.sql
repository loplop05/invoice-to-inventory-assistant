/*
Invoice-to-Inventory Assistant: initial SQL Server schema.

Fresh empty database only; use python -m invoice_app.database initialize.
Existing databases use ordered migrations, never this snapshot.
The app will create internal SKUs in Python by reading the next value from
dbo.InternalSkuSequence and formatting it as NEW-000001, NEW-000002, and so on.
*/

CREATE SEQUENCE dbo.InternalSkuSequence
    AS BIGINT
    START WITH 1
    INCREMENT BY 1;
GO

CREATE TABLE dbo.Suppliers
(
    SupplierId INT IDENTITY(1,1) NOT NULL
        CONSTRAINT PK_Suppliers PRIMARY KEY,
    SupplierName NVARCHAR(200) NOT NULL
        CONSTRAINT UQ_Suppliers_SupplierName UNIQUE,
    CreatedAt DATETIME2 NOT NULL
        CONSTRAINT DF_Suppliers_CreatedAt DEFAULT SYSUTCDATETIME()
);
GO

CREATE TABLE dbo.Products
(
    ProductId INT IDENTITY(1,1) NOT NULL
        CONSTRAINT PK_Products PRIMARY KEY,
    InternalSKU NVARCHAR(30) NOT NULL
        CONSTRAINT UQ_Products_InternalSKU UNIQUE,
    ProductName NVARCHAR(300) NOT NULL,
    Barcode NVARCHAR(100) NULL,
    QuantityOnHand DECIMAL(18,3) NOT NULL
        CONSTRAINT DF_Products_QuantityOnHand DEFAULT (0),
    PurchaseCost DECIMAL(18,4) NULL,
    SellingPrice DECIMAL(18,4) NULL,
    IsActive BIT NOT NULL
        CONSTRAINT DF_Products_IsActive DEFAULT (1),
    CreatedAt DATETIME2 NOT NULL
        CONSTRAINT DF_Products_CreatedAt DEFAULT SYSUTCDATETIME(),
    CONSTRAINT CK_Products_QuantityOnHand_NonNegative
        CHECK (QuantityOnHand >= 0),
    CONSTRAINT CK_Products_PurchaseCost_NonNegative
        CHECK (PurchaseCost IS NULL OR PurchaseCost >= 0),
    CONSTRAINT CK_Products_SellingPrice_NonNegative
        CHECK (SellingPrice IS NULL OR SellingPrice >= 0)
);
GO

CREATE UNIQUE INDEX UX_Products_Barcode
    ON dbo.Products (Barcode)
    WHERE Barcode IS NOT NULL;
GO

CREATE TABLE dbo.SupplierProductCodes
(
    SupplierProductCodeId INT IDENTITY(1,1) NOT NULL
        CONSTRAINT PK_SupplierProductCodes PRIMARY KEY,
    SupplierId INT NOT NULL,
    ProductId INT NOT NULL,
    SupplierSKU NVARCHAR(100) NOT NULL,
    SourceInvoiceId BIGINT NOT NULL,
    CONSTRAINT FK_SupplierProductCodes_Suppliers
        FOREIGN KEY (SupplierId) REFERENCES dbo.Suppliers (SupplierId),
    CONSTRAINT FK_SupplierProductCodes_Products
        FOREIGN KEY (ProductId) REFERENCES dbo.Products (ProductId),
    CONSTRAINT UQ_SupplierProductCodes_Supplier_SKU
        UNIQUE (SupplierId, SupplierSKU)
);
GO

CREATE TABLE dbo.Invoices
(
    InvoiceId BIGINT IDENTITY(1,1) NOT NULL
        CONSTRAINT PK_Invoices PRIMARY KEY,
    SupplierId INT NULL,
    SupplierNameText NVARCHAR(200) NULL,
    InvoiceNumber NVARCHAR(100) NULL,
    InvoiceDate DATE NULL,
    OriginalFileName NVARCHAR(260) NOT NULL,
    StoredFilePath NVARCHAR(500) NOT NULL,
    Status NVARCHAR(20) NOT NULL
        CONSTRAINT DF_Invoices_Status DEFAULT (N'Uploaded'),
    DuplicateOfInvoiceId BIGINT NULL,
    UploadedAt DATETIME2 NOT NULL
        CONSTRAINT DF_Invoices_UploadedAt DEFAULT SYSUTCDATETIME(),
    CONSTRAINT FK_Invoices_Suppliers
        FOREIGN KEY (SupplierId) REFERENCES dbo.Suppliers (SupplierId),
    CONSTRAINT FK_Invoices_DuplicateOf
        FOREIGN KEY (DuplicateOfInvoiceId) REFERENCES dbo.Invoices (InvoiceId),
    CONSTRAINT CK_Invoices_Status
        CHECK (Status IN (N'Uploaded', N'Processing', N'Quarantined',
                          N'Processed', N'Duplicate', N'Failed'))
);
GO

ALTER TABLE dbo.SupplierProductCodes
    ADD CONSTRAINT FK_SupplierProductCodes_SourceInvoice
    FOREIGN KEY (SourceInvoiceId) REFERENCES dbo.Invoices (InvoiceId);
GO

CREATE INDEX IX_Invoices_Supplier_InvoiceNumber
    ON dbo.Invoices (SupplierId, InvoiceNumber);
GO

CREATE UNIQUE INDEX UX_Invoices_Processed_Supplier_InvoiceNumber
    ON dbo.Invoices (SupplierId, InvoiceNumber)
    WHERE Status = N'Processed'
      AND SupplierId IS NOT NULL
      AND InvoiceNumber IS NOT NULL;
GO

CREATE TABLE dbo.AgentRuns
(
    AgentRunId BIGINT IDENTITY(1,1) NOT NULL
        CONSTRAINT PK_AgentRuns PRIMARY KEY,
    InvoiceId BIGINT NULL,
    ModelName NVARCHAR(100) NULL,
    ResponseId NVARCHAR(200) NULL,
    ProposalJson NVARCHAR(MAX) NULL,
    ToolCallsJson NVARCHAR(MAX) NOT NULL,
    ValidationIssuesJson NVARCHAR(MAX) NOT NULL,
    FinalStatus NVARCHAR(20) NOT NULL,
    ErrorText NVARCHAR(2000) NULL,
    CreatedAt DATETIME2 NOT NULL
        CONSTRAINT DF_AgentRuns_CreatedAt DEFAULT SYSUTCDATETIME(),
    CONSTRAINT FK_AgentRuns_Invoices
        FOREIGN KEY (InvoiceId) REFERENCES dbo.Invoices (InvoiceId),
    CONSTRAINT CK_AgentRuns_FinalStatus
        CHECK (FinalStatus IN (N'Processed', N'Duplicate', N'Quarantined', N'Failed'))
);
GO

CREATE INDEX IX_AgentRuns_InvoiceId
    ON dbo.AgentRuns (InvoiceId);
GO

CREATE TABLE dbo.InvoiceLines
(
    InvoiceLineId BIGINT IDENTITY(1,1) NOT NULL
        CONSTRAINT PK_InvoiceLines PRIMARY KEY,
    InvoiceId BIGINT NOT NULL,
    LineNumber INT NOT NULL,
    ProductId INT NULL,
    RawProductName NVARCHAR(300) NOT NULL,
    SupplierItemCode NVARCHAR(100) NULL,
    Barcode NVARCHAR(100) NULL,
    Quantity DECIMAL(18,3) NULL,
    UnitPurchaseCost DECIMAL(18,4) NULL,
    Status NVARCHAR(20) NOT NULL
        CONSTRAINT DF_InvoiceLines_Status DEFAULT (N'Pending'),
    CONSTRAINT FK_InvoiceLines_Invoices
        FOREIGN KEY (InvoiceId) REFERENCES dbo.Invoices (InvoiceId),
    CONSTRAINT FK_InvoiceLines_Products
        FOREIGN KEY (ProductId) REFERENCES dbo.Products (ProductId),
    CONSTRAINT UQ_InvoiceLines_Invoice_LineNumber
        UNIQUE (InvoiceId, LineNumber),
    CONSTRAINT CK_InvoiceLines_Quantity_Positive
        CHECK (Quantity IS NULL OR Quantity > 0),
    CONSTRAINT CK_InvoiceLines_UnitPurchaseCost_NonNegative
        CHECK (UnitPurchaseCost IS NULL OR UnitPurchaseCost >= 0),
    CONSTRAINT CK_InvoiceLines_Status
        CHECK (Status IN (N'Pending', N'Ready', N'Posted', N'Skipped', N'Quarantined'))
);
GO

CREATE TABLE dbo.ProcessingIssues
(
    ProcessingIssueId BIGINT IDENTITY(1,1) NOT NULL
        CONSTRAINT PK_ProcessingIssues PRIMARY KEY,
    InvoiceId BIGINT NOT NULL,
    InvoiceLineId BIGINT NULL,
    IssueType NVARCHAR(40) NOT NULL,
    Description NVARCHAR(1000) NOT NULL,
    DetectedValue NVARCHAR(1000) NULL,
    MissingFields NVARCHAR(500) NULL,
    Status NVARCHAR(20) NOT NULL
        CONSTRAINT DF_ProcessingIssues_Status DEFAULT (N'Open'),
    CreatedAt DATETIME2 NOT NULL
        CONSTRAINT DF_ProcessingIssues_CreatedAt DEFAULT SYSUTCDATETIME(),
    ResolvedAt DATETIME2 NULL,
    CONSTRAINT FK_ProcessingIssues_Invoices
        FOREIGN KEY (InvoiceId) REFERENCES dbo.Invoices (InvoiceId),
    CONSTRAINT FK_ProcessingIssues_InvoiceLines
        FOREIGN KEY (InvoiceLineId) REFERENCES dbo.InvoiceLines (InvoiceLineId),
    CONSTRAINT CK_ProcessingIssues_Status
        CHECK (Status IN (N'Open', N'Resolved'))
);
GO

/* Durable review state; existing installations use migration 004 instead. */
CREATE TABLE dbo.ReviewDrafts
(
    DraftId UNIQUEIDENTIFIER NOT NULL CONSTRAINT PK_ReviewDrafts PRIMARY KEY,
    SourcePath NVARCHAR(500) NOT NULL CONSTRAINT UQ_ReviewDrafts_SourcePath UNIQUE,
    SourceHash CHAR(64) NOT NULL,
    OriginalFileName NVARCHAR(260) NOT NULL,
    SnapshotJson NVARCHAR(MAX) NOT NULL,
    Actor NVARCHAR(200) NULL,
    Status NVARCHAR(20) NOT NULL CONSTRAINT DF_ReviewDrafts_Status DEFAULT N'Uploaded',
    Version INT NOT NULL CONSTRAINT DF_ReviewDrafts_Version DEFAULT 1,
    InvoiceId BIGINT NULL CONSTRAINT FK_ReviewDrafts_Invoice REFERENCES dbo.Invoices(InvoiceId),
    TargetPath NVARCHAR(500) NULL,
    FileReady BIT NOT NULL CONSTRAINT DF_ReviewDrafts_FileReady DEFAULT 0,
    AgentRunId BIGINT NULL CONSTRAINT FK_ReviewDrafts_Run REFERENCES dbo.AgentRuns(AgentRunId),
    CreatedAt DATETIME2 NOT NULL CONSTRAINT DF_ReviewDrafts_Created DEFAULT SYSUTCDATETIME(),
    UpdatedAt DATETIME2 NOT NULL CONSTRAINT DF_ReviewDrafts_Updated DEFAULT SYSUTCDATETIME(),
    CONSTRAINT CK_ReviewDrafts_Status CHECK (Status IN
        (N'Uploaded', N'PendingReview', N'Processed', N'Duplicate', N'Quarantined')),
    CONSTRAINT CK_ReviewDrafts_Snapshot CHECK
        (ISJSON(SnapshotJson) = 1 AND DATALENGTH(SnapshotJson) <= 2000000),
    CONSTRAINT CK_ReviewDrafts_Terminal CHECK
        ((Status IN (N'Uploaded', N'PendingReview') AND InvoiceId IS NULL AND TargetPath IS NULL)
         OR (Status IN (N'Processed', N'Duplicate', N'Quarantined') AND InvoiceId IS NOT NULL AND TargetPath IS NOT NULL))
);
GO
CREATE INDEX IX_ReviewDrafts_Status ON dbo.ReviewDrafts(Status, UpdatedAt);
GO

/* Fresh snapshot includes migrations 001 through 004. */
CREATE TABLE dbo.SchemaVersion
(
    Id INT NOT NULL CONSTRAINT PK_SchemaVersion PRIMARY KEY CHECK (Id = 1),
    Version INT NOT NULL CHECK (Version >= 0)
);
GO
INSERT INTO dbo.SchemaVersion (Id, Version) VALUES (1, 4);
GO
