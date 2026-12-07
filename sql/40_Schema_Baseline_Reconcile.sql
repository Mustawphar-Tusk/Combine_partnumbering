/* ============================================================
   sql/40 - SCHEMA BASELINE RECONCILE (idempotent, additive).

   Brings a database built from sql/00..39 up to the LIVE schema. Before this
   file, four tables were created outside sql/ (by Python loaders / one-off
   scripts) and three tables were later altered by one-off scripts, so a rebuild
   from sql/ alone did not match the running database:

     created outside sql/ : cfg.FeasibleConstraint, cfg.VocabularyMap,
                            cfg.AuditLog, price.DeanMotorPrice
     altered outside sql/ : cfg.SeriesFieldOption  (+SizeCode, size-scoped
                                                    unique/active index)
                            cfg.ConstraintFieldMap (family-scoped, composite PK)
                            cfg.FeasibleConstraint (+PumpFamilyId, +Option4)
     objects created outside sql/ : cfg.vw_SegmentCombinationLookup,
                            cfg.vw_SFOToComboMap, cfg.usp_LookupBySKU,
                            cfg.usp_LookupBySKU_Registry

   Captured from the live PumpConfiguratorDB on 2026-08-27. On the live database
   every statement below is a no-op (each step checks before it changes).
   ============================================================ */
SET NOCOUNT ON;
GO

/* ---------- cfg.FeasibleConstraint (cross-field allow/deny rows, 1..4 legs) ---------- */
IF OBJECT_ID('cfg.FeasibleConstraint','U') IS NULL
BEGIN
    CREATE TABLE cfg.FeasibleConstraint (
        FeasibleConstraintId bigint IDENTITY(1,1) NOT NULL PRIMARY KEY,
        TableName            varchar(50)   NOT NULL,
        Option1Field         varchar(100)  NOT NULL,
        Option1Value         nvarchar(500) NOT NULL,
        Option2Field         varchar(100)  NULL,
        Option2Value         nvarchar(500) NULL,
        Option3Field         varchar(100)  NULL,
        Option3Value         nvarchar(500) NULL,
        Allowed              varchar(20)   NOT NULL DEFAULT ('Allowed'),
        SeriesApplicability  varchar(20)   NOT NULL DEFAULT ('ALL_SERIES'),
        Description          nvarchar(1000) NULL,
        PumpFamilyId         int           NOT NULL,
        Option4Field         varchar(100)  NULL,
        Option4Value         nvarchar(500) NULL
    );
    CREATE INDEX IX_FeasibleConstraint_Lookup
        ON cfg.FeasibleConstraint (Option1Field, Option1Value, Option2Field);
END;
GO
-- columns added later by one-off scripts (d110_add_family_scoping, d110_add_option4)
IF COL_LENGTH('cfg.FeasibleConstraint','PumpFamilyId') IS NULL
BEGIN
    ALTER TABLE cfg.FeasibleConstraint ADD PumpFamilyId int NULL;
    EXEC('UPDATE cfg.FeasibleConstraint SET PumpFamilyId =
          (SELECT PumpFamilyId FROM cfg.PumpFamily WHERE FamilyCode = ''FYBROC'')
          WHERE PumpFamilyId IS NULL;
          ALTER TABLE cfg.FeasibleConstraint ALTER COLUMN PumpFamilyId int NOT NULL;');
END;
GO
IF COL_LENGTH('cfg.FeasibleConstraint','Option4Field') IS NULL
    ALTER TABLE cfg.FeasibleConstraint ADD Option4Field varchar(100) NULL, Option4Value nvarchar(500) NULL;
GO

/* ---------- cfg.ConstraintFieldMap (constraint label -> SFO FieldCode, per family) ----------
   sql/21 creates an older shape (surrogate Id + global unique labels) that cannot
   hold the same label for two families. If that old shape is present and EMPTY it
   is replaced with the live shape; if it holds rows, stop for a manual migration. */
IF OBJECT_ID('cfg.ConstraintFieldMap','U') IS NOT NULL
   AND COL_LENGTH('cfg.ConstraintFieldMap','ConstraintFieldMapId') IS NOT NULL
BEGIN
    IF EXISTS (SELECT 1 FROM cfg.ConstraintFieldMap)
        THROW 54000, 'cfg.ConstraintFieldMap has the old sql/21 shape and contains rows; migrate manually to (ConstraintFieldName, SFOFieldCode, PumpFamilyId).', 1;
    DROP TABLE cfg.ConstraintFieldMap;
END;
GO
IF OBJECT_ID('cfg.ConstraintFieldMap','U') IS NULL
    CREATE TABLE cfg.ConstraintFieldMap (
        ConstraintFieldName varchar(100) NOT NULL,
        SFOFieldCode        varchar(100) NOT NULL,
        PumpFamilyId        int          NOT NULL,
        CONSTRAINT PK_ConstraintFieldMap PRIMARY KEY (ConstraintFieldName, PumpFamilyId)
    );
GO

/* ---------- cfg.SeriesFieldOption: per-size applicability (d110_add_sizecode) ---------- */
IF COL_LENGTH('cfg.SeriesFieldOption','SizeCode') IS NULL
    ALTER TABLE cfg.SeriesFieldOption ADD SizeCode varchar(60) NULL;
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id = OBJECT_ID('cfg.SeriesFieldOption')
               AND name = 'IX_SeriesFieldOption_SizeScope')
    CREATE INDEX IX_SeriesFieldOption_SizeScope ON cfg.SeriesFieldOption
        (MetadataPublicationId, PumpFamilyId, SeriesCode, SizeCode, FieldCode)
        INCLUDE (OptionValue, IsStandard);
GO
-- the active-row uniqueness index must include SizeCode (Dean publishes the same
-- value for several sizes of a series; Fybroc rows all have SizeCode NULL)
IF NOT EXISTS (
    SELECT 1 FROM sys.index_columns ic
    JOIN sys.indexes i ON i.object_id = ic.object_id AND i.index_id = ic.index_id
    JOIN sys.columns c ON c.object_id = ic.object_id AND c.column_id = ic.column_id
    WHERE i.object_id = OBJECT_ID('cfg.SeriesFieldOption')
      AND i.name = 'UX_SeriesFieldOption_ActiveRelation' AND c.name = 'SizeCode')
BEGIN
    IF EXISTS (SELECT 1 FROM sys.indexes WHERE object_id = OBJECT_ID('cfg.SeriesFieldOption')
               AND name = 'UX_SeriesFieldOption_ActiveRelation')
        DROP INDEX UX_SeriesFieldOption_ActiveRelation ON cfg.SeriesFieldOption;
    CREATE UNIQUE INDEX UX_SeriesFieldOption_ActiveRelation ON cfg.SeriesFieldOption
        (MetadataPublicationId, PumpFamilyId, FieldCode, SeriesCode, SizeCode, OptionValue)
        WHERE IsActive = 1;
END;
GO

/* ---------- cfg.VocabularyMap (numbering-sheet spelling -> SFO spelling) ---------- */
IF OBJECT_ID('cfg.VocabularyMap','U') IS NULL
    CREATE TABLE cfg.VocabularyMap (
        FieldCode  varchar(100)  NOT NULL,
        ComboValue nvarchar(500) NOT NULL,
        SFOValue   nvarchar(500) NOT NULL,
        PRIMARY KEY (FieldCode, ComboValue)
    );
GO

/* ---------- cfg.AuditLog (written by src/api/audit.py) ---------- */
IF OBJECT_ID('cfg.AuditLog','U') IS NULL
BEGIN
    CREATE TABLE cfg.AuditLog (
        AuditLogId   bigint IDENTITY(1,1) NOT NULL PRIMARY KEY,
        UserId       varchar(200)  NOT NULL,
        DisplayName  nvarchar(300) NULL,
        Email        nvarchar(300) NULL,
        Action       varchar(50)   NOT NULL,
        ResourceType varchar(100)  NOT NULL,
        ResourceId   varchar(200)  NULL,
        DetailsJson  nvarchar(max) NULL,
        EventAt      datetime2(0)  NOT NULL DEFAULT (SYSUTCDATETIME())
    );
    CREATE INDEX IX_AuditLog_User   ON cfg.AuditLog (UserId, EventAt);
    CREATE INDEX IX_AuditLog_Action ON cfg.AuditLog (Action, EventAt);
END;
GO

/* ---------- price.DeanMotorPrice (Motor Numbering.xlsm price per 4-char motor code) ---------- */
IF OBJECT_ID('price.DeanMotorPrice','U') IS NULL
    CREATE TABLE price.DeanMotorPrice (
        MotorCode        char(4)       NOT NULL PRIMARY KEY,
        Amount           decimal(19,4) NULL,
        IsContactFactory bit           NOT NULL,
        Brand            nvarchar(50)  NULL,
        SourceRow        int           NULL,
        LoadedAt         datetime2(0)  NOT NULL DEFAULT (SYSUTCDATETIME()),
        PermutationNo    int           NULL
    );
GO
IF COL_LENGTH('price.DeanMotorPrice','PermutationNo') IS NULL
    ALTER TABLE price.DeanMotorPrice ADD PermutationNo int NULL;
GO

/* ---------- views / procedures created outside sql/ (definitions copied from live) ---------- */
-- ##### cfg.vw_SegmentCombinationLookup
CREATE OR ALTER VIEW cfg.vw_SegmentCombinationLookup AS
    SELECT SegmentCode, CombinationKey, CombinationKeyHash, SegmentValue, SelectionsJson, FamilyCode
    FROM stg.SegmentCombinationImport
    WHERE ImportBatchId IN (
        SELECT ImportBatchId FROM stg.SegmentCombinationImportBatch
        WHERE FamilyCode = 'FYBROC' AND Status = 'Loaded'
    );
GO

-- ##### cfg.vw_SFOToComboMap
CREATE OR ALTER VIEW cfg.vw_SFOToComboMap AS
SELECT FieldCode, SFOValue, ComboValue
FROM cfg.VocabularyMap;
GO

-- ##### cfg.usp_LookupBySKU
CREATE OR ALTER PROCEDURE cfg.usp_LookupBySKU
    @SKU varchar(100)
AS
BEGIN
    SET NOCOUNT ON;

    SELECT
        cp.ConfiguredProductId,
        cp.SKUCode AS SKU,
        cp.PartNumber,
        cp.ConfigurationSignature,
        cp.CanonicalConfiguration AS ConfigurationJson,
        cp.CreatedAt,
        cp.CreatedBy,
        pf.FamilyCode,
        ps.SeriesCode
    FROM cfg.ConfiguredProduct cp
    INNER JOIN cfg.PumpFamily pf ON pf.PumpFamilyId = cp.PumpFamilyId
    LEFT JOIN cfg.PumpSeries ps ON ps.PumpSeriesId = cp.PumpSeriesId
    WHERE cp.SKUCode = @SKU;

    IF @@ROWCOUNT = 0
        THROW 52100, 'SKU not found in configured product registry.', 1;
END;
GO

-- ##### cfg.usp_LookupBySKU_Registry
CREATE OR ALTER PROCEDURE cfg.usp_LookupBySKU_Registry
    @SKU varchar(200)
AS
BEGIN
    SET NOCOUNT ON;

    SELECT
        cpr.ConfiguredProductRegistryId,
        cpr.PumpFamilyId,
        cpr.ConfigurationSignature,
        cpr.PartNumber,
        cpr.SKU,
        cpr.CanonicalConfigurationJson,
        cpr.SelectionsJson,
        cpr.SegmentsJson,
        cpr.RuntimeRevision,
        cpr.CreatedAt
    FROM cfg.ConfiguredProductRegistry cpr
    WHERE cpr.SKU = @SKU;

    IF @@ROWCOUNT = 0
        THROW 52101, 'SKU not found in configured product registry.', 1;
END;
GO

PRINT 'sql/40: schema baseline reconciled.';
GO
