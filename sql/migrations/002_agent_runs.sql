/* Keep extraction, tool, validation, and final-outcome history for evaluation. */

IF OBJECT_ID(N'dbo.AgentRuns', N'U') IS NULL
BEGIN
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

    CREATE INDEX IX_AgentRuns_InvoiceId
        ON dbo.AgentRuns (InvoiceId);
END;
GO
