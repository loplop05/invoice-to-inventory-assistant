/* Additive only. Apply manually to an isolated database first. No data rewrites. */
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
