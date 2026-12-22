// Declarations of the public Cubism Core C API that the open Cubism Native
// Framework and flet-anim's bridge call. Written for this project from the API
// reference (https://docs.live2d.com/en/cubism-sdk-manual/cubism-core-api-reference/);
// nothing of Live2D's Core is in it. In the browser app/wasm/live2d.js implements
// these functions on the Web Core each user supplies. The numbers of the blend
// types are this file's own: live2d.js translates the Web Core's to them by name.
#pragma once

#define csmApi
#define csmCallingConvention

#ifdef __cplusplus
extern "C" {
#endif

typedef struct csmMoc csmMoc;
typedef struct csmModel csmModel;
typedef unsigned int csmVersion;
typedef unsigned int csmMocVersion;
typedef unsigned char csmFlags;
typedef int csmParameterType;
typedef struct { float X, Y; } csmVector2;
typedef struct { float X, Y, Z, W; } csmVector4;
typedef void (*csmLogFunction)(const char* message);

enum { csmAlignofMoc = 64, csmAlignofModel = 16 };

enum {
    csmBlendAdditive = 1 << 0,
    csmBlendMultiplicative = 1 << 1,
    csmIsDoubleSided = 1 << 2,
    csmIsInvertedMask = 1 << 3
};

enum {
    csmIsVisible = 1 << 0,
    csmVisibilityDidChange = 1 << 1,
    csmOpacityDidChange = 1 << 2,
    csmDrawOrderDidChange = 1 << 3,
    csmRenderOrderDidChange = 1 << 4,
    csmVertexPositionsDidChange = 1 << 5,
    csmBlendColorDidChange = 1 << 6
};

enum { csmParameterType_Normal = 0, csmParameterType_BlendShape = 1 };

enum {
    csmMocVersion_Unknown = 0,
    csmMocVersion_30 = 1,
    csmMocVersion_33 = 2,
    csmMocVersion_40 = 3,
    csmMocVersion_42 = 4,
    csmMocVersion_50 = 5,
    csmMocVersion_53 = 6
};

// The order of COLORS in live2d.js.
enum {
    csmColorBlendType_Normal,
    csmColorBlendType_AddCompatible,
    csmColorBlendType_MultiplyCompatible,
    csmColorBlendType_Add,
    csmColorBlendType_AddGlow,
    csmColorBlendType_Darken,
    csmColorBlendType_Multiply,
    csmColorBlendType_ColorBurn,
    csmColorBlendType_LinearBurn,
    csmColorBlendType_Lighten,
    csmColorBlendType_Screen,
    csmColorBlendType_ColorDodge,
    csmColorBlendType_Overlay,
    csmColorBlendType_SoftLight,
    csmColorBlendType_HardLight,
    csmColorBlendType_LinearLight,
    csmColorBlendType_Hue,
    csmColorBlendType_Color
};

// The open Web Framework counts them in this order as well.
enum {
    csmAlphaBlendType_Over,
    csmAlphaBlendType_Atop,
    csmAlphaBlendType_Out,
    csmAlphaBlendType_ConjointOver,
    csmAlphaBlendType_DisjointOver
};

csmVersion csmGetVersion();
csmMocVersion csmGetLatestMocVersion();
csmMocVersion csmGetMocVersion(const void* address, const unsigned int size);
int csmHasMocConsistency(void* address, const unsigned int size);
csmLogFunction csmGetLogFunction();
void csmSetLogFunction(csmLogFunction handler);
csmMoc* csmReviveMocInPlace(void* address, const unsigned int size);
unsigned int csmGetSizeofModel(const csmMoc* moc);
csmModel* csmInitializeModelInPlace(const csmMoc* moc, void* address, const unsigned int size);
void csmUpdateModel(csmModel* model);
void csmReadCanvasInfo(const csmModel* model, csmVector2* size, csmVector2* origin, float* pixelsPerUnit);

const int* csmGetRenderOrders(const csmModel* model);
int csmGetParameterCount(const csmModel* model);
const char** csmGetParameterIds(const csmModel* model);
const csmParameterType* csmGetParameterTypes(const csmModel* model);
const float* csmGetParameterMinimumValues(const csmModel* model);
const float* csmGetParameterMaximumValues(const csmModel* model);
const float* csmGetParameterDefaultValues(const csmModel* model);
float* csmGetParameterValues(csmModel* model);
const int* csmGetParameterRepeats(const csmModel* model);
int csmGetPartCount(const csmModel* model);
const char** csmGetPartIds(const csmModel* model);
float* csmGetPartOpacities(csmModel* model);
const int* csmGetPartParentPartIndices(const csmModel* model);
const int* csmGetPartOffscreenIndices(const csmModel* model);
int csmGetDrawableCount(const csmModel* model);
const char** csmGetDrawableIds(const csmModel* model);
const csmFlags* csmGetDrawableConstantFlags(const csmModel* model);
const csmFlags* csmGetDrawableDynamicFlags(const csmModel* model);
const int* csmGetDrawableBlendModes(const csmModel* model);
const int* csmGetDrawableTextureIndices(const csmModel* model);
const float* csmGetDrawableOpacities(const csmModel* model);
const int* csmGetDrawableMaskCounts(const csmModel* model);
const int** csmGetDrawableMasks(const csmModel* model);
const int* csmGetDrawableVertexCounts(const csmModel* model);
const csmVector2** csmGetDrawableVertexPositions(const csmModel* model);
const csmVector2** csmGetDrawableVertexUvs(const csmModel* model);
const int* csmGetDrawableIndexCounts(const csmModel* model);
const unsigned short** csmGetDrawableIndices(const csmModel* model);
const csmVector4* csmGetDrawableMultiplyColors(const csmModel* model);
const csmVector4* csmGetDrawableScreenColors(const csmModel* model);
const int* csmGetDrawableParentPartIndices(const csmModel* model);
void csmResetDrawableDynamicFlags(csmModel* model);
int csmGetOffscreenCount(const csmModel* model);
const int* csmGetOffscreenBlendModes(const csmModel* model);
const float* csmGetOffscreenOpacities(const csmModel* model);
const int* csmGetOffscreenOwnerIndices(const csmModel* model);
const csmVector4* csmGetOffscreenMultiplyColors(const csmModel* model);
const csmVector4* csmGetOffscreenScreenColors(const csmModel* model);
const int* csmGetOffscreenMaskCounts(const csmModel* model);
const int** csmGetOffscreenMasks(const csmModel* model);
const csmFlags* csmGetOffscreenConstantFlags(const csmModel* model);

#ifdef __cplusplus
}
#endif
