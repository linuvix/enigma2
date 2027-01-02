#include <lib/gdi/font.h>

#include <stdio.h>
#include <stdlib.h>
#include <ctype.h>
#include <pthread.h>
#include <sys/types.h>
#include <unistd.h>
#include <byteswap.h>
#include <stdint.h>
#include <iterator>

#ifndef BYTE_ORDER
#error "no BYTE_ORDER defined!"
#endif

// use this for init Freetype...
#include <ft2build.h>
#include FT_FREETYPE_H
#define FTC_Image_Cache_New(a,b)	FTC_ImageCache_New(a,b)
#define FTC_SBit_Cache_New(a,b)		FTC_SBitCache_New(a,b)
#define FTC_SBit_Cache_Lookup(a,b,c,d)	FTC_SBitCache_Lookup(a,b,c,d,NULL)

#include <lib/base/eerror.h>
#include <lib/gdi/lcd.h>
#include <lib/gdi/grc.h>
#include <lib/base/elock.h>
#include <lib/base/init.h>
#include <lib/base/init_num.h>

#include <fribidi/fribidi.h>
#include <hb.h>
#include <hb-ft.h>

#include <map>
#define register      // Deprecated in C++11

fontRenderClass *fontRenderClass::instance;

static pthread_mutex_t ftlock=PTHREAD_ADAPTIVE_MUTEX_INITIALIZER_NP;

struct fntColorCacheKey
{
	gRGB start, end;
	fntColorCacheKey(const gRGB &start, const gRGB &end)
		: start(start), end(end)
	{
	}
	bool operator <(const fntColorCacheKey &c) const
	{
		if (start < c.start)
			return 1;
		else if (start == c.start)
			return end < c.end;
		return 0;
	}
};

std::map<fntColorCacheKey,gLookup> colorcache;

static gLookup &getColor(const gPalette &pal, const gRGB &start, const gRGB &end)
{
	fntColorCacheKey key(start, end);
	std::map<fntColorCacheKey,gLookup>::iterator i=colorcache.find(key);
	if (i != colorcache.end())
		return i->second;
	gLookup &n=colorcache.insert(std::pair<fntColorCacheKey,gLookup>(key,gLookup())).first->second;
//	eDebug("[Font] creating new font color cache entry %02x%02x%02x%02x .. %02x%02x%02x%02x", start.a, start.r, start.g, start.b,
//		end.a, end.r, end.g, end.b);
	n.build(16, pal, start, end);
//	eDebugNoNewLineStart("[Font] ");
//	for (int i=0; i<16; i++)
//		eDebugNoNewLine("%02x|%02x%02x%02x%02x ", (int)n.lookup[i], pal.data[n.lookup[i]].a, pal.data[n.lookup[i]].r, pal.data[n.lookup[i]].g, pal.data[n.lookup[i]].b);
//	eDebugNoNewLine("\n");
	return n;
}

fontRenderClass *fontRenderClass::getInstance()
{
	return instance;
}

FT_Error myFTC_Face_Requester(	FTC_FaceID	face_id,
				FT_Library	library,
				FT_Pointer	request_data,
				FT_Face*	aface)
{
	return ((fontRenderClass*)request_data)->FTC_Face_Requester(face_id, aface);
}


FT_Error fontRenderClass::FTC_Face_Requester(FTC_FaceID	face_id, FT_Face* aface)
{
	fontListEntry *font=(fontListEntry *)face_id;
	if (!font)
		return -1;

//	eDebug("[Font] FTC_Face_Requester (%s)", font->face.c_str());

	int error;
	if ((error=FT_New_Face(library, font->filename.c_str(), 0, aface)))
	{
		eDebug("[Font] Failed: %m");
		return error;
	}
	FT_Select_Charmap(*aface, ft_encoding_unicode);
	return 0;
}

int fontRenderClass::getFaceProperties(const std::string &face, FTC_FaceID &id, int &renderflags)
{
	for (fontListEntry *f=font; f; f=f->next)
	{
		if (f->face == face)
		{
			id = (FTC_FaceID)f;
			renderflags = f->renderflags;
			return 0;
		}
	}
	return -1;
}

inline FT_Error fontRenderClass::getGlyphBitmap(FTC_Image_Desc *font, GlyphIndex glyph_index, FTC_SBit *sbit)
{
	return FTC_SBit_Cache_Lookup(sbitsCache, font, glyph_index, sbit);
}

inline FT_Error fontRenderClass::getGlyphImage(FTC_Image_Desc *font, GlyphIndex glyph_index, FT_Glyph *glyph, FT_Glyph *borderglyph, int bordersize)
{
	FT_Glyph image;
	FT_Error err = FTC_ImageCache_Lookup(imageCache, font, glyph_index, &image, NULL);
	if (err) return err;

	if (glyph)
	{
		err = FT_Glyph_Copy(image, glyph);
		if (err) return err;
	}

	if (borderglyph && bordersize)
	{
		err = FT_Glyph_Copy(image, borderglyph);
		if (err) return err;
		if (bordersize != strokerRadius)
		{
			strokerRadius = bordersize;
			FT_Stroker_Set(stroker, strokerRadius, FT_STROKER_LINECAP_ROUND, FT_STROKER_LINEJOIN_ROUND, 0);
		}
		err = FT_Glyph_Stroke(borderglyph, stroker, 1);
	}
	return err;
}

std::string fontRenderClass::AddFont(const std::string &filename, const std::string &name, int scale, int renderflags)
{
	eDebugNoNewLineStart("[Font] Adding font '%s'", filename.c_str());
	int error;
	FT_Face face;

	singleLock s(ftlock);
	if ((error=FT_New_Face(library, filename.c_str(), 0, &face)))
	{
		eWarning("[Font] Failed: %m");
		return std::string();
	}
	FT_Done_Face(face);

	fontListEntry *n = new fontListEntry;
	n->filename = filename;
	n->face = name;
	n->scale = scale;
	n->renderflags = renderflags;
	n->next=font;
	font=n;

	eDebugNoNewLine(" -> '%s'.\n", n->face.c_str());

	return n->face;
}

fontRenderClass::fontListEntry::~fontListEntry()
{
}

fontRenderClass::fontRenderClass(): fb(fbClass::getInstance())
{
	instance=this;
	eDebug("[Font] Initializing lib...");
	{
		if (FT_Init_FreeType(&library))
		{
			eDebug("[Font] Initializing failed!");
			return;
		}
	}
	eDebug("[Font] Loading fonts...");
	font=0;

	int maxbytes=4*1024*1024;
	eDebug("[Font] Intializing font cache, using max. %dMB...", maxbytes/1024/1024);
	fflush(stdout);
	{
		if (FTC_Manager_New(library, 8, 8, maxbytes, myFTC_Face_Requester, this, &cacheManager))
		{
			eDebug("[Font] Initializing font cache failed!");
			return;
		}
		if (!cacheManager)
		{
			eDebug("[Font] Initializing font cache manager error!");
			return;
		}
		if (FTC_SBit_Cache_New(cacheManager, &sbitsCache))
		{
			eDebug("[Font] Initializing font cache sbit failed!");
			return;
		}
		if (FTC_Image_Cache_New(cacheManager, &imageCache))
		{
			eDebug("[Font] Initializing font cache imagecache failed!");
		}
		if (FT_Stroker_New(library, &stroker))
		{
			eDebug("[Font] Initializing font stroker failed!");
		}
	}
	strokerRadius = -1;
	return;
}

float fontRenderClass::getLineHeight(const gFont& font)
{
	if (!instance)
		return 0;
	ePtr<Font> fnt;
	getFont(fnt, font.family.c_str(), font.pointSize);
	if (!fnt)
		return 0;
	singleLock s(ftlock);
	FT_Face current_face;
	if ((FTC_Manager_LookupFace(cacheManager, fnt->scaler.face_id, &current_face) < 0) ||
		(FTC_Manager_LookupSize(cacheManager, &fnt->scaler, &fnt->size) < 0))
	{
		eDebug("[Font] FTC_Manager_Lookup_Size failed!");
		return 0;
	}
	int height = current_face->size->metrics.height;
	if (!height)
	{
		/* some fonts don't have height filled in. Estimate it based on the bbox dimensions. */
		/* Usually, 'height' is less than the complete boundingbox height, so we use only yMax, to avoid getting a much too large line spacing */
		height = FT_MulFix(current_face->bbox.yMax, current_face->size->metrics.y_scale);
	}
	return (height>>6);
}

fontRenderClass::~fontRenderClass()
{
	singleLock s(ftlock);
	while(font)
	{
		fontListEntry *f=font;
		font=font->next;
		delete f;
	}
//	auskommentiert weil freetype und enigma die kritische masse des suckens ueberschreiten.
//	FTC_Manager_Done(cacheManager);
//	FT_Done_FreeType(library);
}

int fontRenderClass::getFont(ePtr<Font> &font, const std::string &face, int size, int tabwidth)
{
	FTC_FaceID id;
	int renderflags;
	if (getFaceProperties(face, id, renderflags) < 0)
	{
		font = 0;
		return -1;
	}
	font = new Font(this, id, size * ((fontListEntry*)id)->scale / 100, tabwidth, renderflags);
	return 0;
}

// get all font faces (names) available in enigma2
std::vector<std::string> fontRenderClass::getFontFaces()
{
	std::vector<std::string> v;
	for (fontListEntry *f=font; f; f=f->next)
	{
		v.push_back(f->face);
	}
	return v;
}

void addFont(const char *filename, const char *alias, int scale_factor, int is_replacement, int renderflags)
{
	fontRenderClass::getInstance()->AddFont(filename, alias, scale_factor, renderflags);
	if (is_replacement == 1)
		eTextPara::setReplacementFont(alias);
	else if (is_replacement == -1)
		eTextPara::setFallbackFont(alias);

}

DEFINE_REF(Font);

Font::Font(fontRenderClass *render, FTC_FaceID faceid, int isize, int tw, int renderflags): tabwidth(tw)
{
	renderer=render;
	font.face_id = faceid;
	font.width = isize;
	font.height = isize;
	font.flags = renderflags;
	scaler.face_id = faceid;
	scaler.width = isize;
	scaler.height = isize;
	scaler.pixel = 1;
	height=isize;
	if (tabwidth==-1)
		tabwidth=8*isize;
//	font.image_type |= ftc_image_flag_autohinted;
}

Font::~Font()
{
}

inline FT_Error Font::getGlyphBitmap(GlyphIndex glyph_index, FTC_SBit *sbit)
{
	return renderer->getGlyphBitmap(&font, glyph_index, sbit);
}

inline FT_Error Font::getGlyphImage(GlyphIndex glyph_index, FT_Glyph *glyph, FT_Glyph *borderglyph, int bordersize)
{
	return renderer->getGlyphImage(&font, glyph_index, glyph, borderglyph, bordersize);
}

DEFINE_REF(eTextPara);
int eTextPara::appendGlyph(Font *current_font, FT_Face current_face, FT_UInt glyphIndex, int flags, int rflags, int border, bool last,
		bool activate_newcolor, unsigned long newcolor, int shaped_advance)
{
	int xadvance, top, left, height;
	pGlyph ng;
	int xborder = 0;

	if (border)
	{
		/* TODO: scale border radius with current_font scaling */
		if (current_font->getGlyphImage(glyphIndex, &ng.image, &ng.borderimage, 64 * border))
			return 1;
		if (ng.image && ng.image->format != FT_GLYPH_FORMAT_BITMAP)
		{
			FT_Glyph_To_Bitmap(&ng.image, FT_RENDER_MODE_NORMAL, NULL, 1);
			if (ng.image->format != FT_GLYPH_FORMAT_BITMAP) return 1;
		}
		if (ng.borderimage && ng.borderimage->format != FT_GLYPH_FORMAT_BITMAP)
		{
			FT_Glyph_To_Bitmap(&ng.borderimage, FT_RENDER_MODE_NORMAL, NULL, 1);
			if (ng.borderimage->format != FT_GLYPH_FORMAT_BITMAP) return 1;
		}
		FT_BitmapGlyph glyph = NULL;
		if (ng.borderimage)
		{
			xadvance = ng.borderimage->advance.x;
			/*
			 * NOTE: our boundingbox calculation uses xadvance, and ignores glyph width.
			 * This is fine for all glyphs, except the last one (i.e. rightmost, for left-to-right rendering)
			 * For border glyphs, xadvance is significantly smaller than the glyph width.
			 * In fact, border glyphs often have the same xadvance as normal glyphs, borders
			 * are allowed to overlap.
			 * As a result, the boundingbox is calculated too small, the actual glyphs won't
			 * fit into it, and depending on the alignment, one of the borders on the sides
			 * will be cut off.
			 * Ideally, the boundingbox calculation should be rewritten, to use both advance and glyph dimensions.
			 * However, for now we adjust xadvance of the last glyph, so the current calculation will produce
			 * a better fitting boundingbox for border glyphs.
			 *
			 * The compensation equals half of the difference between 'normal' glyph width,
			 * and border glyph width. (half the width difference is on the left, and half on the right
			 * of the glyph, we only need to compensate for the part on the right)
			 * And since xadvance is in 16.16 units, we use (dW/2) << 16 = dW << 15
			 */
			if (last)
			{
				xadvance += (((FT_BitmapGlyph)ng.borderimage)->bitmap.width - ((FT_BitmapGlyph)ng.image)->bitmap.width) << 15;
			}
			if (!previous)
			{
				/* Move the first character, to make sure the border does not get cut off by the boundingbox (xborder is in pixel units, so just divide the width difference by two)  */
				xborder = (((FT_BitmapGlyph)ng.borderimage)->bitmap.width - ((FT_BitmapGlyph)ng.image)->bitmap.width) / 2;
			}
			glyph = (FT_BitmapGlyph)ng.borderimage;
		}
		else if (ng.image)
		{
			xadvance = ng.image->advance.x;
			glyph = (FT_BitmapGlyph)ng.image;
		}
		else
		{
			return 1;
		}
		xadvance >>= 16;

		top = glyph->top;
		left = glyph->left;
		height = glyph->bitmap.rows;
	}
	else
	{
		FTC_SBit glyph;
		if (current_font->getGlyphBitmap(glyphIndex, &glyph))
			return 1;

		xadvance = glyph->xadvance;
		top = glyph->top;
		left = glyph->left;
		height = glyph->height;
	}

	/* HarfBuzz has already applied Arabic contextual positioning and
	 * kerning. Use its advance rather than FreeType's isolated-glyph
	 * advance, which otherwise produces incorrect spacing for ligatures
	 * and joining forms. A negative value means use the legacy advance. */
	if (shaped_advance >= 0)
		xadvance = shaped_advance;

	int nx=cursor.x();

	nx+=xadvance;

	if ((rflags & RS_WRAP) && (nx >= area.right()))
	{
		int cnt = 0;
		glyphString::reverse_iterator i(glyphs.rbegin());
			/* find first possibility (from end to begin) to break */
		while (i != glyphs.rend())
		{
			if (i->flags&(GS_CANBREAK|GS_ISFIRST)) /* stop on either space/hyphen/shy or start of line (giving up) */
				break;
			cnt++;
			++i;
		}

			/* if ... */
		if (i != glyphs.rend()  /* ... we found anything */
			&& (i->flags&GS_CANBREAK) /* ...and this is a space/hyphen/soft-hyphen */
			&& (!(i->flags & GS_ISFIRST)) /* ...and this is not an start of line (line with just a single space/hyphen) */
			&& cnt ) /* ... and there are actual non-space characters after this */
		{
				/* if we have a soft-hyphen, and used that for breaking, turn it into a real hyphen */
			if (i->flags & GS_SOFTHYPHEN)
			{
				i->flags &= ~GS_SOFTHYPHEN;
				i->flags |= GS_HYPHEN;
			}
			--i; /* skip the space/hypen/softhyphen */
			int linelength=cursor.x()-i->x;
			i->flags|=GS_ISFIRST; /* make this a line start */
			ePoint offset=ePoint(i->x, i->y);
			newLine(rflags);
			offset-=cursor;

				/* and move everything to the end into the next line. */
			do
			{
				i->x-=offset.x();
				i->y-=offset.y();
				i->bbox.moveBy(-offset.x(), -offset.y());
				--lineChars.back();
				++charCount;
			} while (i-- != glyphs.rbegin()); // rearrange them into the next line
			cursor+=ePoint(linelength, 0);  // put the cursor after that line
		} else
		{
			if (cnt)
			{
				newLine(rflags);
				flags|=GS_ISFIRST;
			}
		}
	}

	int kern=0;
	if (previous && use_kerning && current_face)
	{
		FT_Vector delta;
		if (!FT_Get_Kerning(current_face, previous, glyphIndex, ft_kerning_default, &delta))
			kern=delta.x>>6;
	}

	ng.bbox.setLeft(((flags&GS_ISFIRST)|cursor.x()) + left + xborder);
	ng.bbox.setTop( cursor.y() - top );
	ng.bbox.setHeight( height );

	xadvance += kern + xborder;
	ng.bbox.setWidth(xadvance);

	ng.x = cursor.x() + kern + xborder;
	ng.y = cursor.y();
	ng.w = xadvance;

	ng.font = current_font;
	ng.glyph_index = glyphIndex;
	ng.flags = flags;

	if (activate_newcolor)
	{
		ng.flags |= GS_COLORCHANGE;
		ng.newcolor = newcolor;
	}

	glyphs.push_back(ng);
	++charCount;

		/* when we have a SHY, don't xadvance. It will either be the last in the line (when used for breaking), or not displayed. */
	if (!(flags & GS_SOFTHYPHEN))
		cursor += ePoint(xadvance, 0);
	previous = glyphIndex;
	return 0;
}

void eTextPara::calc_bbox()
{
	if (!glyphs.size())
	{
		bboxValid = 0;
		boundBox = eRect();
		return;
	}

	bboxValid = 1;

	glyphString::iterator i(glyphs.begin());

	boundBox = i->bbox;
	++i;

	for (; i != glyphs.end(); ++i)
	{
		if (i->flags & (GS_ISSPACE|GS_SOFTHYPHEN))
			continue;
		if ( i->bbox.left() < boundBox.left() )
			boundBox.setLeft( i->bbox.left() );
		if ( i->bbox.right() > boundBox.right() )
			boundBox.setRight( i->bbox.right() );
	}
	boundBox.setTop(area.y());
	boundBox.setBottom(area.y() + totalheight);
//	eDebug("[eTextPara] boundBox left = %i, top = %i, right = %i, bottom = %i", boundBox.left(), boundBox.top(), boundBox.right(), boundBox.bottom() );
}

void eTextPara::newLine(int flags)
{
	if (maximum.width()<cursor.x())
		maximum.setWidth(cursor.x());
	cursor.setX(left);
	int height = current_face->size->metrics.height;
	if (!height)
	{
		/* some fonts don't have height filled in. Estimate it based on the bbox dimensions. */
		/* Usually, 'height' is less than the complete boundingbox height, so we use only yMax, to avoid getting a much too large line spacing */
		height = FT_MulFix(current_face->bbox.yMax, current_face->size->metrics.y_scale);
	}
	height >>= 6;

	lineOffsets.push_back(cursor.y());
	lineChars.push_back(charCount);
	lineDirections.push_back(currentLineRtl ? 1 : 0);
	charCount=0;

	cursor+=ePoint(0, height);
	if (maximum.height()<cursor.y())
		maximum.setHeight(cursor.y());
	previous=0;
	totalheight += height;
}

eTextPara::~eTextPara()
{
	clear();
}

void eTextPara::setFont(const gFont *font)
{
	ePtr<Font> fnt, replacement, fallback, arabic;
	fontRenderClass::getInstance()->getFont(fnt, font->family.c_str(), font->pointSize);
	if (!fnt)
		eWarning("[eTextPara] Font '%s' is missing!", font->family.c_str());
	fontRenderClass::getInstance()->getFont(replacement, replacement_facename.c_str(), font->pointSize);
	fontRenderClass::getInstance()->getFont(fallback, fallback_facename.c_str(), font->pointSize);

	/* Keep the skin's normal font for Latin text. Arabic-script text gets
	 * its own face so skins do not need to change their default font. */
	fontRenderClass::getInstance()->getFont(arabic, "NotoArabic", font->pointSize);
	setFont(fnt, replacement, fallback);
	arabic_font = arabic;
	arabic_face = 0;
	if (arabic_font)
	{
		/* FTC_Manager and its face cache are shared by all text renderers.
		 * Keep every cache-manager operation under ftlock, just like the
		 * normal, replacement and fallback font lookups above. */
		singleLock s(ftlock);
		if (FTC_Manager_LookupFace(fontRenderClass::instance->cacheManager,
			arabic_font->scaler.face_id, &arabic_face) < 0 ||
			FTC_Manager_LookupSize(fontRenderClass::instance->cacheManager,
			&arabic_font->scaler, &arabic_font->size) < 0)
		{
			eDebug("[eTextPara] setFont: Arabic fallback font lookup failed!");
			arabic_font = 0;
			arabic_face = 0;
		}
	}
}

std::string eTextPara::replacement_facename;
std::string eTextPara::fallback_facename;
std::set<int> eTextPara::forced_replaces;

void eTextPara::setFont(Font *fnt, Font *replacement, Font *fallback)
{
	if (!fnt)
		return;
	current_font=fnt;
	replacement_font=replacement;
	fallback_font=fallback;
	singleLock s(ftlock);

			// we ask for replacment_font first becauseof the cache
	if (replacement_font)
	{
		if ((FTC_Manager_LookupFace(fontRenderClass::instance->cacheManager,
						replacement_font->scaler.face_id,
						&replacement_face) < 0) ||
			(FTC_Manager_LookupSize(fontRenderClass::instance->cacheManager,
						&replacement_font->scaler,
						&replacement_font->size) < 0))
		{
			eDebug("[eTextPara] setFont: FTC_Manager_Lookup_Size replacement_font failed!");
			return;
		}
	}
	if (current_font)
	{
		if ((FTC_Manager_LookupFace(fontRenderClass::instance->cacheManager,
						current_font->scaler.face_id,
						&current_face) < 0) ||
			(FTC_Manager_LookupSize(fontRenderClass::instance->cacheManager,
						&current_font->scaler,
						&current_font->size) < 0))
		{
			eDebug("[eTextPara] setFont: FTC_Manager_Lookup_Size current_font failed!");
			return;
		}
	}
	fallback_face = 0;
	if (fallback_font)
	{
		if ((FTC_Manager_LookupFace(fontRenderClass::instance->cacheManager,
						fallback_font->scaler.face_id,
						&fallback_face) < 0) ||
			(FTC_Manager_LookupSize(fontRenderClass::instance->cacheManager,
						&fallback_font->scaler,
						&fallback_font->size) < 0))
		{
			eDebug("[eTextPara] FTC_Manager_Lookup_Size failed!");
			return;
		}
	}
	arabic_face = 0;
	previous=0;
	use_kerning=FT_HAS_KERNING(current_face);
}

void
shape (std::vector<unsigned long> &string, const std::vector<unsigned long> &text);

int eTextPara::renderString(const char *string, int rflags, int border)
{
	singleLock s(ftlock);

	if (!current_font)
	{
		eWarning("[eTextPara] renderString: No current_font!");
		return -1;
	}

	if ((FTC_Manager_LookupFace(fontRenderClass::instance->cacheManager,
					current_font->scaler.face_id,
					&current_face) < 0) ||
		(FTC_Manager_LookupSize(fontRenderClass::instance->cacheManager,
					&current_font->scaler,
					&current_font->size) < 0))
	{
		eDebug("[eTextPara] renderString: FTC_Manager_Lookup_Size current_font failed!");
		return -1;
	}

	/* Refresh all cached faces while holding ftlock. FTC cache entries may be
	 * reclaimed as other faces/sizes are looked up, so do not rely on raw
	 * FT_Face pointers saved by setFont() for a later renderString() call. */
	if (replacement_font)
	{
		if (FTC_Manager_LookupFace(fontRenderClass::instance->cacheManager,
			replacement_font->scaler.face_id, &replacement_face) < 0 ||
			FTC_Manager_LookupSize(fontRenderClass::instance->cacheManager,
			&replacement_font->scaler, &replacement_font->size) < 0)
			replacement_face = 0;
	}
	else
		replacement_face = 0;

	if (fallback_font)
	{
		if (FTC_Manager_LookupFace(fontRenderClass::instance->cacheManager,
			fallback_font->scaler.face_id, &fallback_face) < 0 ||
			FTC_Manager_LookupSize(fontRenderClass::instance->cacheManager,
			&fallback_font->scaler, &fallback_font->size) < 0)
			fallback_face = 0;
	}
	else
		fallback_face = 0;

	arabic_face = 0;
	if (arabic_font)
	{
		if (FTC_Manager_LookupFace(fontRenderClass::instance->cacheManager,
			arabic_font->scaler.face_id, &arabic_face) < 0 ||
			FTC_Manager_LookupSize(fontRenderClass::instance->cacheManager,
			&arabic_font->scaler, &arabic_font->size) < 0)
			arabic_face = 0;
	}

	if (!current_face || !current_face->size)
	{
		eWarning("[eTextPara] renderString: No valid current face/size after cache lookup!");
		return -1;
	}

	if (cursor.y()==-1)
	{
		int height = current_face->size->metrics.height;
		int ascender = current_face->size->metrics.ascender;
		if (!height || !ascender)
		{
			int ymax = FT_MulFix(current_face->bbox.yMax, current_face->size->metrics.y_scale);
			if (!height)
			{
				/* some fonts don't have height filled in. Estimate it based on the bbox dimensions. */
				/* For the first line we calculate the full boundingbox height, this gives the best result when centering vertically */
				height = ymax - FT_MulFix(current_face->bbox.yMin, current_face->size->metrics.y_scale);
			}
			if (!ascender)
				ascender = ymax;
		}
		totalheight = height >> 6;
		cursor=ePoint(area.x(), area.y()+(ascender>>6));
		left=cursor.x();
	}

	std::vector<unsigned long> uc_string, uc_visual;
	if (string)
		uc_string.reserve(strlen(string));

	const char *p = string ? string : "";

	while (*p)
	{
		unsigned int unicode=(unsigned char)*p++;

		if (unicode & 0x80) // we have (hopefully) UTF8 here, and we assume that the encoding is VALID
		{
			if ((unicode & 0xE0)==0xC0) // two bytes
			{
				unicode&=0x1F;
				unicode<<=6;
				if (*p)
					unicode|=(*p++)&0x3F;
			} else if ((unicode & 0xF0)==0xE0) // three bytes
			{
				unicode&=0x0F;
				unicode<<=6;
				if (*p)
					unicode|=(*p++)&0x3F;
				unicode<<=6;
				if (*p)
					unicode|=(*p++)&0x3F;
			} else if ((unicode & 0xF8)==0xF0) // four bytes
			{
				unicode&=0x07;
				unicode<<=6;
				if (*p)
					unicode|=(*p++)&0x3F;
				unicode<<=6;
				if (*p)
					unicode|=(*p++)&0x3F;
				unicode<<=6;
				if (*p)
					unicode|=(*p++)&0x3F;
			}
		}
		uc_string.push_back(unicode);
	}

	std::vector<unsigned long> bidi_input;
	if (arabic_face)
		bidi_input = uc_string;
	else
	{
		/* Preserve the legacy path if a skin has not registered NotoArabic. */
		shape(bidi_input, uc_string);
	}

		// Resolve bidi order one paragraph at a time. FriBidi's log2vis()
	// operates on a single paragraph; passing the complete multi-line
	// About/ScrollLabel text makes direction resolution bleed across line
	// boundaries and can visually mix Arabic labels with neighbouring
	// Latin values. Keep explicit and escaped line breaks intact.
	int size = bidi_input.size();
	FriBidiCharType dir = FRIBIDI_TYPE_ON;
	uc_visual.clear();
	uc_visual.reserve(size);
	std::vector<int> visual_line_rtl;
	visual_line_rtl.reserve(size);
	bool paragraph_rtl = false;

	auto reorderParagraph = [&](size_t begin, size_t end) -> bool
	{
		if (begin == end)
			return true;

		std::vector<FriBidiChar> logical(end - begin);
		std::vector<FriBidiChar> visual(end - begin);
		std::copy(bidi_input.begin() + begin, bidi_input.begin() + end, logical.begin());

		FriBidiCharType paragraph_dir = FRIBIDI_TYPE_ON;
		if (!fribidi_log2vis(logical.data(), logical.size(), &paragraph_dir,
			visual.data(), 0, 0, 0))
			return false;

		paragraph_rtl = (paragraph_dir & FRIBIDI_MASK_RTL) != 0;
		if (paragraph_rtl)
			dir = FRIBIDI_TYPE_RTL;
		else if (dir == FRIBIDI_TYPE_ON)
			dir = FRIBIDI_TYPE_LTR;

		uc_visual.insert(uc_visual.end(), visual.begin(), visual.end());
		visual_line_rtl.insert(visual_line_rtl.end(), visual.size(), paragraph_rtl ? 1 : 0);
		return true;
	};

	size_t paragraph_start = 0;
	for (size_t pos = 0; pos < bidi_input.size();)
	{
		// Enigma2 accepts both real line separators and the escaped \\n
		// sequence as line breaks in rendered text.
		if (bidi_input[pos] == '\\' && pos + 1 < bidi_input.size() &&
			bidi_input[pos + 1] == 'n')
		{
			if (!reorderParagraph(paragraph_start, pos))
				return -1;
			uc_visual.push_back(bidi_input[pos]);
			uc_visual.push_back(bidi_input[pos + 1]);
			visual_line_rtl.push_back(paragraph_rtl ? 1 : 0);
			visual_line_rtl.push_back(paragraph_rtl ? 1 : 0);
			pos += 2;
			paragraph_start = pos;
		}
		else if (bidi_input[pos] == '\n' || bidi_input[pos] == 0x8A ||
			bidi_input[pos] == 0xE08A)
		{
			if (!reorderParagraph(paragraph_start, pos))
				return -1;
			uc_visual.push_back(bidi_input[pos]);
			visual_line_rtl.push_back(paragraph_rtl ? 1 : 0);
			++pos;
			paragraph_start = pos;
		}
		else
			++pos;
	}
	if (!reorderParagraph(paragraph_start, bidi_input.size()))
		return -1;

	glyphs.reserve(size);

	unsigned long newcolor = 0;
	bool activate_newcolor = false;
	bool activate_colorreset = false;
	int nextflags = 0;

	for (std::vector<unsigned long>::const_iterator i(uc_visual.begin());
		i != uc_visual.end(); ++i)
	{
		size_t visual_index = std::distance(uc_visual.cbegin(), i);
		currentLineRtl = visual_index < visual_line_rtl.size() && visual_line_rtl[visual_index] != 0;
		/* FriBidi has already put this run in visual order. Restore its
		 * logical order for HarfBuzz, which then returns RTL glyph order. */
		unsigned long first = *i;
		bool arabic_digit = (first >= 0x0660 && first <= 0x0669) ||
			(first >= 0x06F0 && first <= 0x06F9);
		bool arabic_run_start = !arabic_digit && ((first >= 0x0600 && first <= 0x06FF) ||
			(first >= 0x0750 && first <= 0x077F) ||
			(first >= 0x0870 && first <= 0x089F) ||
			(first >= 0x08A0 && first <= 0x08FF) ||
			(first >= 0xFB50 && first <= 0xFDFF) ||
			(first >= 0xFE70 && first <= 0xFEFF) ||
			(first >= 0x10EC0 && first <= 0x10EFF) ||
			(first >= 0x1EE00 && first <= 0x1EEFF));

		if (arabic_face && arabic_run_start && !(rflags & RS_DIRECT))
		{
			std::vector<unsigned long> run;
			std::vector<unsigned long>::const_iterator run_end = i;
			while (run_end != uc_visual.end())
			{
				unsigned long ch = *run_end;
				bool digit = (ch >= 0x0660 && ch <= 0x0669) ||
					(ch >= 0x06F0 && ch <= 0x06F9);
				bool arabic_char = !digit && ((ch >= 0x0600 && ch <= 0x06FF) ||
					(ch >= 0x0750 && ch <= 0x077F) ||
					(ch >= 0x0870 && ch <= 0x089F) ||
					(ch >= 0x08A0 && ch <= 0x08FF) ||
					(ch >= 0xFB50 && ch <= 0xFDFF) ||
					(ch >= 0xFE70 && ch <= 0xFEFF) ||
					(ch >= 0x10EC0 && ch <= 0x10EFF) ||
					(ch >= 0x1EE00 && ch <= 0x1EEFF) ||
					ch == 0x200C || ch == 0x200D);
				/* Arabic combining marks, including Quranic annotation marks. */
				bool mark = (ch >= 0x0610 && ch <= 0x061A) ||
					(ch >= 0x064B && ch <= 0x065F) || ch == 0x0670 ||
					(ch >= 0x06D6 && ch <= 0x06ED) ||
					(ch >= 0x0898 && ch <= 0x089F) ||
					(ch >= 0x08D3 && ch <= 0x08FF);
				if (!arabic_char && !mark)
					break;
				run.push_back(ch);
				++run_end;
			}

			std::reverse(run.begin(), run.end());
			std::vector<hb_codepoint_t> hb_run(run.begin(), run.end());

			/* Prefer a single face that covers the complete run. Shaping a
			 * whole run in its fallback face preserves joining and mark
			 * placement; per-character substitution after shaping does not. */
			Font *candidate_fonts[4] = { arabic_font, current_font, replacement_font, fallback_font };
			FT_Face candidate_faces[4] = { arabic_face, current_face, replacement_face, fallback_face };
			Font *shaped_font = 0;
			FT_Face shaped_face = 0;
			int best_score = -1;
			for (int candidate = 0; candidate < 4; ++candidate)
			{
				if (!candidate_fonts[candidate] || !candidate_faces[candidate])
					continue;
				int score = 0;
				int required = 0;
				for (std::vector<unsigned long>::const_iterator ch = run.begin(); ch != run.end(); ++ch)
				{
					if (*ch == 0x200C || *ch == 0x200D)
						continue;
					++required;
					if (FT_Get_Char_Index(candidate_faces[candidate], *ch))
						++score;
				}
				if (score == required)
				{
					shaped_font = candidate_fonts[candidate];
					shaped_face = candidate_faces[candidate];
					best_score = score;
					break;
				}
				if (score > best_score)
				{
					best_score = score;
					shaped_font = candidate_fonts[candidate];
					shaped_face = candidate_faces[candidate];
				}
			}

			hb_font_t *run_hb_font = (best_score > 0 && shaped_face) ?
				hb_ft_font_create_referenced(shaped_face) : NULL;
			hb_buffer_t *buffer = run_hb_font ? hb_buffer_create() : NULL;
			bool shaped_ok = buffer != NULL && !hb_run.empty();
			if (shaped_ok)
			{
				hb_buffer_add_codepoints(buffer, &hb_run[0], (int)hb_run.size(), 0, (int)hb_run.size());
				shaped_ok = hb_buffer_allocation_successful(buffer);
				if (shaped_ok)
				{
					hb_buffer_set_direction(buffer, HB_DIRECTION_RTL);
					hb_buffer_guess_segment_properties(buffer);
					hb_shape(run_hb_font, buffer, NULL, 0);
					shaped_ok = hb_buffer_allocation_successful(buffer);
				}
				unsigned int glyph_count = 0;
				hb_glyph_info_t *infos = hb_buffer_get_glyph_infos(buffer, &glyph_count);
				hb_glyph_position_t *positions = hb_buffer_get_glyph_positions(buffer, &glyph_count);
				shaped_ok = shaped_ok && glyph_count > 0 && infos != NULL && positions != NULL;
				if (shaped_ok)
				{
					bool old_kerning = use_kerning;
					use_kerning = 0;
					for (unsigned int g = 0; g < glyph_count; ++g)
					{
						int glyph_flags = (g == 0) ? nextflags : 0;
						if (g == 0)
							nextflags = 0;
						if (g == 0 && activate_colorreset)
							glyph_flags |= GS_COLORRESET;

						FT_UInt shaped_glyph = infos[g].codepoint;
						Font *glyph_font = shaped_font;
						FT_Face glyph_face = shaped_face;
						if (!shaped_glyph)
						{
							/* Last-resort glyph fallback for a character absent
							 * from every face selected for this run. */
							unsigned long source_char = hb_run[infos[g].cluster < hb_run.size() ? infos[g].cluster : 0];
							FT_Face faces[3] = { current_face, replacement_face, fallback_face };
							Font *fonts[3] = { current_font, replacement_font, fallback_font };
							for (int fallback = 0; fallback < 3 && !shaped_glyph; ++fallback)
							{
								if (faces[fallback])
								{
									shaped_glyph = FT_Get_Char_Index(faces[fallback], source_char);
									if (shaped_glyph)
									{
										glyph_font = fonts[fallback];
										glyph_face = faces[fallback];
									}
								}
							}
						}

						if (shaped_glyph)
						{
							int advance = (positions[g].x_advance >= 0) ?
								(positions[g].x_advance + 32) >> 6 :
								(-positions[g].x_advance + 32) >> 6;
							if (appendGlyph(glyph_font, glyph_face, shaped_glyph,
								glyph_flags, rflags, border,
								run_end == uc_visual.end() && g == glyph_count - 1,
								g == 0 && activate_newcolor, newcolor, advance) == 0 && !glyphs.empty())
							{
								int xoff = positions[g].x_offset >> 6;
								int yoff = -(positions[g].y_offset >> 6);
								glyphs.back().x += xoff;
								glyphs.back().y += yoff;
								glyphs.back().bbox.moveBy(xoff, yoff);
							}
						}
					}
					use_kerning = old_kerning;
					previous = 0;
					activate_newcolor = false;
					activate_colorreset = false;
				}
			}

			if (buffer)
				hb_buffer_destroy(buffer);
			if (run_hb_font)
				hb_font_destroy(run_hb_font);

			if (shaped_ok)
			{
				if (run_end != uc_visual.end())
					i = run_end - 1;
				else
					i = uc_visual.end() - 1;
				continue;
			}
			/* If HarfBuzz cannot allocate/shape this run, fall through to
			 * the legacy glyph path rather than silently dropping the text. */
		}

		int isprintable=1;
		int flags = nextflags;
		unsigned long chr = *i;

		if (!(rflags&RS_DIRECT))
		{
			/* detect linefeeds and set flag GS_LF for the last glyph in this line */
			if ((i + 1) != uc_visual.end())
			{
				unsigned long c = *(i + 1);
				if (c == '\n' || c == 0x8A || c == 0xE08A /* linefeed */
					|| (c == '\\' && (i + 2) != uc_visual.end() && *(i + 2) == 'n')) /* escaped linefeed */
				{
					flags |= GS_LF;
				}
			}

			switch (chr)
			{
			case '\\':
			{
				if ((i + 1) != uc_visual.end())
				{
					unsigned long c = *(i+1);
					switch (c)
					{
						case 'n':
							i++;
							goto newline;
						case 't':
							i++;
							goto tab;
						case 'r':
							i++;
							goto nprint;
						case 'c':
						{
							char color[8];
							int codeidx;
							for (codeidx = 0; codeidx < 8; codeidx++)
							{
								if ((i + 2 + codeidx) == uc_visual.end()) break;
								color[codeidx] = (char)((*(i + 2 + codeidx)) & 0xff);
								// Hex digits + legacy color notation (: ; < = > ?)
								unsigned char c = (unsigned char)color[codeidx];
								if (!(isxdigit(c) || (c >= ':' && c <= '?')))
									break;
							}
							if (codeidx == 8)
							{
								newcolor = gRGB(color).argb();
								activate_newcolor = true;
								activate_colorreset = false;
								isprintable = 0;
								i += 1 + codeidx;
							}
							else
							{
								isprintable = 1;
							}
							break;
						}
						case 'C':
							isprintable = 0;
							activate_colorreset = true;
							activate_newcolor = false;
							i++;
							break;
						default:
						;
					}
				}
				break;
			}
			case '\t':
tab:				isprintable=0;
				cursor+=ePoint(current_font->tabwidth, 0);
				cursor-=ePoint(cursor.x()%current_font->tabwidth, 0);
				break;
			case 0x8A:
			case 0xE08A:
			case '\n':
newline:			isprintable=0;
				newLine(rflags);
				nextflags|=GS_ISFIRST;
				break;
			case '\r':
			case 0x86: case 0xE086:
			case 0x87: case 0xE087:
nprint:				isprintable=0;
				break;
			case 0xAD: // soft-hyphen
				flags |= GS_SOFTHYPHEN;
				chr = 0x2010; /* hyphen */
				break;
			case 0x2010:
			case '-':
				flags |= GS_HYPHEN;
				break;
			case ' ':
				flags|=GS_ISSPACE;
			default:
				break;
			}
		}
		if (isprintable)
		{
			nextflags = 0;

			if (activate_colorreset)
				flags |= GS_COLORRESET;

			FT_UInt index = 0;
			Font *glyph_font = current_font;
			FT_Face glyph_face = current_face;

				/* FIXME: our font doesn't seem to have a hyphen, so use hyphen-minus for it. */
			if (chr == 0x2010)
				chr = '-';

			/* Arabic, Persian and Kurdish blocks. Prefer Noto Arabic even when
			 * the skin's primary font happens to contain a partial Arabic set. */
			bool arabic_script =
				(chr >= 0x0600 && chr <= 0x06FF) ||
				(chr >= 0x0750 && chr <= 0x077F) ||
				(chr >= 0x08A0 && chr <= 0x08FF) ||
				(chr >= 0xFB50 && chr <= 0xFDFF) ||
				(chr >= 0xFE70 && chr <= 0xFEFF);
			if (arabic_script && arabic_font && arabic_face &&
				forced_replaces.find(chr) == forced_replaces.end())
			{
				index = (rflags & RS_DIRECT) ? chr : FT_Get_Char_Index(arabic_face, chr);
				if (index)
				{
					glyph_font = arabic_font;
					glyph_face = arabic_face;
				}
			}

			if (!index && forced_replaces.find(chr) == forced_replaces.end())
				index=(rflags&RS_DIRECT)? chr : FT_Get_Char_Index(current_face, chr);

			if (!index)
			{
				if (replacement_face)
					index=(rflags&RS_DIRECT)? chr : FT_Get_Char_Index(replacement_face, chr);

				if (!index)
				{
					if (fallback_face)
						index=(rflags&RS_DIRECT)? chr : FT_Get_Char_Index(fallback_face, chr);
					if (!index)
						eDebug("[eTextPara] unicode U+%4lx not present", chr);
					else
						appendGlyph(fallback_font, fallback_face, index, flags, rflags, border, i == uc_visual.end() - 1, activate_newcolor, newcolor);
				}
				else
					appendGlyph(replacement_font, replacement_face, index, flags, rflags, border, i == uc_visual.end() - 1, activate_newcolor, newcolor);
			} else
				appendGlyph(glyph_font, glyph_face, index, flags, rflags, border, i == uc_visual.end() - 1, activate_newcolor, newcolor);

			activate_newcolor = false;
			activate_colorreset = false;
		}
	}
	bboxValid=false;
	calc_bbox();
	if (dir & FRIBIDI_MASK_RTL)
	{
		doTopBottomReordering=true;
	}
	if (charCount)
	{
		lineOffsets.push_back(cursor.y());
		lineChars.push_back(charCount);
		lineDirections.push_back(currentLineRtl ? 1 : 0);
		charCount=0;
	}
	return 0;
}

void eTextPara::blit(gDC &dc, const ePoint &offset, const gRGB &cbackground, const gRGB &foreground, bool border)
{
	if (glyphs.empty()) return;

	singleLock s(ftlock);

	if (!current_font)
		return;

	if ((FTC_Manager_LookupFace(fontRenderClass::instance->cacheManager,
					current_font->scaler.face_id,
					&current_face) < 0) ||
		(FTC_Manager_LookupSize(fontRenderClass::instance->cacheManager,
					&current_font->scaler,
					&current_font->size) < 0))
	{
		eDebug("[eTextPara] FTC_Manager_Lookup_Size failed!");
		return;
	}

	ePtr<gPixmap> target;
	dc.getPixmap(target);
	gUnmanagedSurface *surface = target->surface;
	gRGB currentforeground = foreground;
	const gRGB background = (m_blend && surface->bpp == 32) ? gRGB(currentforeground.r, currentforeground.g, currentforeground.b, 200) : cbackground;

	int opcode = -1;

	__u32 lookup32_normal[16];
	__u32 lookup32_invert[16];
	__u16 *lookup16_normal = (__u16*)lookup32_normal; // shares the same memory
	__u16 *lookup16_invert = (__u16*)lookup32_invert;
	gColor *lookup8_normal = 0;
	gColor *lookup8_invert = (gColor*)lookup32_invert;
	__u32 *lookup32;
	__u16 *lookup16;
	gColor *lookup8;

	gRegion sarea(eRect(0, 0, surface->x, surface->y));
	gRegion clip = dc.getClip() & sarea;
	clip &= eRect(area.left() + offset.x(), area.top() + offset.y(), area.width(), area.height()+(current_face->size->metrics.ascender>>6));

	int buffer_stride=surface->stride;

	bool setcolor = true;
	std::list<int>::iterator line_offs_it(lineOffsets.begin());
	std::list<int>::iterator line_chars_it(lineChars.begin());
	int line_offs=0;
	int line_chars=0;
	for (glyphString::iterator i(glyphs.begin()); i != glyphs.end(); ++i, --line_chars)
	{
		while(!line_chars)
		{
			line_offs = *(line_offs_it++);
			line_chars = *(line_chars_it++);
		}
		/* don't do colorchanges in borders */
		if (!border)
		{
			if (i->flags & GS_COLORRESET)
			{
				currentforeground = foreground;
				setcolor = true;
			}
			else if (i->flags & GS_COLORCHANGE)
			{
				currentforeground = i->newcolor;
				setcolor = true;
			}
		}
		if (setcolor)
		{
			setcolor = false;
			if (surface->bpp == 8)
			{
				if (surface->clut.data)
				{
					lookup8_normal=getColor(surface->clut, background, currentforeground).lookup;

					int i;
					for (i=0; i<16; ++i)
						lookup8_invert[i] = lookup8_normal[i^0xF];

					opcode=0;
				} else
					opcode=1;
			}
			else if (surface->bpp == 32)
			{
				opcode = (m_blend) ? 4 : 3;

				for (int i=0; i<16; ++i)
				{
					unsigned char da = background.a, dr = background.r, dg = background.g, db = background.b;
#define BLEND(y, x, a) (y + (((x-y) * a)>>8))

					int sa = i * 16;
					if (sa < 256)
					{
						da = BLEND(background.a, currentforeground.a, sa) & 0xFF;
						dr = BLEND(background.r, currentforeground.r, sa) & 0xFF;
						dg = BLEND(background.g, currentforeground.g, sa) & 0xFF;
						db = BLEND(background.b, currentforeground.b, sa) & 0xFF;
					}
#undef BLEND
					da ^= 0xFF;
					lookup32_normal[i]=db | (dg << 8) | (dr << 16) | (da << 24);;
				}
				for (int i=0; i<16; ++i)
					lookup32_invert[i]=lookup32_normal[i^0xF];
			}
			else if (surface->bpp == 16)
			{
				opcode=2;
				for (int i = 0; i != 16; ++i)
				{
#define BLEND(y, x, a) (y + (((x-y) * a)>>8))
					unsigned char da = background.a, dr = background.r, dg = background.g, db = background.b;
					int sa = i * 16;
					if (sa < 256)
					{
						dr = BLEND(background.r, foreground.r, sa) & 0xFF;
						dg = BLEND(background.g, foreground.g, sa) & 0xFF;
						db = BLEND(background.b, foreground.b, sa) & 0xFF;
					}
#undef BLEND
#if BYTE_ORDER == LITTLE_ENDIAN
					lookup16_normal[i] = bswap_16(((db >> 3) << 11) | ((dg >> 2) << 5) | (dr >> 3));
#else
					lookup16_normal[i] = ((db >> 3) << 11) | ((dg >> 2) << 5) | (dr >> 3);
#endif
					da ^= 0xFF;
				}
				for (int i=0; i<16; ++i)
					lookup16_invert[i]=lookup16_normal[i^0xF];
			}
			else
			{
				eWarning("[eTextPara] Can't render to %dbpp!", surface->bpp);
				return;
			}
		}
		if (i->flags & GS_SOFTHYPHEN)
			continue;

		if (!(i->flags & GS_INVERT))
		{
			lookup8 = lookup8_normal;
			lookup16 = lookup16_normal;
			lookup32 = lookup32_normal;
		}
		else
		{
			lookup8 = lookup8_invert;
			lookup16 = lookup16_invert;
			lookup32 = lookup32_invert;
		}

		int rxbase, rybase;
		__u8 *dbase;
		__u8 *sbase;
		int sxbase;
		int sybase;
		int pitch;

		/* For inverted glyphs a temporary FT_Glyph (grayscale bitmap from
		 * the image cache) is fetched below; remember it here so it can be
		 * freed after the CPU rasterizer below consumes it. Always NULL
		 * for the non-inverted path (which uses the shared sbit cache and
		 * has no per-call allocation of its own). */
		FT_Glyph inv_local = NULL;

		if (i->image)
		{
			FT_BitmapGlyph glyph = border ? (FT_BitmapGlyph)i->borderimage : (FT_BitmapGlyph)i->image;
			if (!glyph->bitmap.buffer) continue;
			rxbase = i->x + glyph->left + offset.x();
			rybase = i->y - glyph->top + offset.y();
			rybase=(doTopBottomReordering ? line_offs : i->y) - glyph->top + offset.y();
			sbase = glyph->bitmap.buffer;
			sxbase = glyph->bitmap.width;
			sybase = glyph->bitmap.rows;
			pitch = glyph->bitmap.pitch;
			/* FreeType reports pitch as the byte stride of the source bitmap.
			 * For some cache modes / bitmap variants it can be 0, smaller than
			 * width, or a bit count rather than a byte count - any of which
			 * makes the row pointer arithmetic below walk into adjacent
			 * memory that reads as 0xFF, turning every glyph into a solid
			 * block of the text colour. Clamp it to at least the glyph width
			 * so a bad pitch can only under-advance (harmless duplicate rows)
			 * rather than over-read into unrelated data. */
			if (pitch < sxbase)
				pitch = sxbase;
		}
		else
		{
			static FTC_SBit glyph_bitmap;
			if (fontRenderClass::instance->getGlyphBitmap(&i->font->font, i->glyph_index, &glyph_bitmap))
				continue;
			rxbase=i->x+glyph_bitmap->left + offset.x();
			rybase=(doTopBottomReordering ? line_offs : i->y) - glyph_bitmap->top + offset.y();
			sbase=glyph_bitmap->buffer;
			sxbase=glyph_bitmap->width;
			sybase=glyph_bitmap->height;
			pitch = glyph_bitmap->pitch;
			/* See the identical clamp in the i->image branch above for why. */
			if (pitch < sxbase)
				pitch = sxbase;

			/* An inverted glyph (GS_INVERT - the marked/selected range of an
			 * editing field, e.g. the block cursor at the current insertion
			 * point) is drawn by the CPU rasterizer below with a colour table
			 * that swaps foreground and background, and it must NOT be offered
			 * to the GPU atlas path: gEGLDC::renderGlyph() has no way to draw
			 * an inverted cell, and the FTC small-bitmap cache can return the
			 * glyph in a packed format whose bytes the rasterizer's (*s)>>4
			 * high-nibble extraction mis-reads as full coverage (15) for every
			 * pixel of the cell - which then gets written as a solid block of
			 * the foreground colour, obscuring the letter underneath it (the
			 * bug this branch is fixing).
			 *
			 * For inverted glyphs, fetch a proper 8bpp grayscale FT_Bitmap
			 * from the image cache instead - it always lands in
			 * FT_PIXEL_MODE_GRAY, one byte per pixel, which the rasterizer
			 * reads correctly. The resulting FT_Glyph is kept in inv_local
			 * (NOT stored on i->image/i->borderimage, which would change
			 * eTextPara's ownership and confuse a later blit() that expects
			 * the original per-instance border glyphs). It is freed right
			 * after the rasterizer loop below consumes it. */
			if (i->flags & GS_INVERT)
			{
				if (!i->font->getGlyphImage(i->glyph_index, &inv_local, NULL, 0) && inv_local)
				{
					if (inv_local->format != FT_GLYPH_FORMAT_BITMAP)
					{
						if (FT_Glyph_To_Bitmap(&inv_local, FT_RENDER_MODE_NORMAL, NULL, 1) ||
							inv_local->format != FT_GLYPH_FORMAT_BITMAP)
						{
							FT_Done_Glyph(inv_local);
							inv_local = NULL;
						}
					}
					if (inv_local)
					{
						FT_BitmapGlyph bg = (FT_BitmapGlyph)inv_local;
						if (bg->bitmap.buffer)
						{
							rxbase = i->x + bg->left + offset.x();
							rybase = (doTopBottomReordering ? line_offs : i->y) - bg->top + offset.y();
							sbase = bg->bitmap.buffer;
							sxbase = bg->bitmap.width;
							sybase = bg->bitmap.rows;
							pitch = bg->bitmap.pitch;
							if (pitch < sxbase)
								pitch = sxbase;
						}
						else
						{
							FT_Done_Glyph(inv_local);
							inv_local = NULL;
						}
					}
				}
			}
			else
			{
				// Offer this glyph to a hardware-accelerated backend (see
				// gEGLDC::renderGlyph()) before falling through to the CPU
				// compositing loop below. Only glyphs from the shared FreeType
				// small-bitmap cache (this branch, keyed by face+size+index) have
				// a stable identity worth atlasing - the i->image branch above
				// (border/pre-rendered glyphs) is per-eTextPara-instance and
				// isn't offered here; see grc.h's gDC::renderGlyph() comment.
				uint64_t glyph_key = (uint64_t)(uintptr_t)i->font->scaler.face_id;
				glyph_key = glyph_key * 1000003ull ^ (uint32_t)i->font->scaler.width;
				glyph_key = glyph_key * 1000003ull ^ (uint32_t)i->font->scaler.height;
				glyph_key = glyph_key * 1000003ull ^ (uint32_t)i->glyph_index;
				if (dc.renderGlyph(ePoint(rxbase, rybase), sbase, sxbase, sybase, pitch, currentforeground, glyph_key))
					continue;
			}
		}
		dc.onGlyphCpuDrawn();
		dbase = (__u8*)(surface->data)+buffer_stride*rybase+rxbase*surface->bypp;
		for (unsigned int c = 0; c < clip.rects.size(); ++c)
		{
			int rx = rxbase, ry = rybase;
			__u8 *d = dbase;
			__u8 *s = sbase;
			int sx = sxbase;
			int sy = sybase;
			if ((sy+ry) >= clip.rects[c].bottom())
				sy = clip.rects[c].bottom()-ry;
			if ((sx+rx) >= clip.rects[c].right())
				sx = clip.rects[c].right()-rx;
			if (rx < clip.rects[c].left())
			{
				int diff=clip.rects[c].left()-rx;
				s+=diff;
				sx-=diff;
				rx+=diff;
				d+=diff*surface->bypp;
			}
			if (ry < clip.rects[c].top())
			{
				int diff=clip.rects[c].top()-ry;
				s+=diff*pitch;
				sy-=diff;
				ry+=diff;
				d+=diff*buffer_stride;
			}
			if ((sx>0) && (sy>0))
			{
				int extra_source_stride = pitch - sx;
				switch (opcode)
				{
				case 0: 		// 4bit lookup to 8bit
					{
						int extra_buffer_stride = buffer_stride - sx;
						__u8 *td=d;
						for (int ay = 0; ay < sy; ay++)
						{
							int ax;

							for (ax=0; ax<sx; ax++)
							{
								int b=(*s++)>>4;
								if(b)
									*td=lookup8[b];
								++td;
							}
							s += extra_source_stride;
							td += extra_buffer_stride;
						}
					}
					break;
				case 1:	// 8bit direct
					{
						int extra_buffer_stride = buffer_stride - sx;
						__u8 *td=d;
						for (int ay = 0; ay < sy; ay++)
						{
							int ax;
							for (ax=0; ax<sx; ax++)
							{
								int b=*s++;
								*td++^=b;
							}
							s += extra_source_stride;
							td += extra_buffer_stride;
						}
					}
					break;
				case 2: // 16bit
					{
						int extra_buffer_stride = (buffer_stride >> 1) - sx;
						__u16 *td = (__u16*)d;
						for (int ay = 0; ay != sy; ay++)
						{
								int ax;
								for (ax = 0; ax != sx; ax++)
								{
									int b = (*s++) >> 4;
									if (b)
										*td = lookup16[b];
									++td;
								}
								s += extra_source_stride;
								td += extra_buffer_stride;
						}
					}
					break;
				case 3: // 32bit
					{
						int extra_buffer_stride = (buffer_stride >> 2) - sx;
						__u32 *td=(__u32*)d;
						for (int ay = 0; ay < sy; ay++)
						{
							int ax;
							for (ax=0; ax<sx; ax++)
							{
								int b=(*s++)>>4;
								if(b)
									/* lookup32[b]'s own alpha byte is only a coverage-interpolated
									   blend towards this text's *nominal* background alpha -- useful
									   for smoothing the RGB colour, but not a truthful "what's really
									   behind this pixel" value. Stamping it verbatim leaves a glyph-
									   shaped, coverage-dependent alpha footprint in the framebuffer
									   (near-transparent at AA edges) for what is otherwise a normal,
									   final, fully-painted pixel. Any later alphablended/rounded-corner
									   widget that composites on top of this (see the opcode 4 "blend"
									   case below) reads that leftover footprint back as if it were the
									   real backdrop, so unrelated text ends up ghosted with the shape
									   of whatever ordinary text was drawn here before it. Force full
									   opacity here instead, keeping only the blended RGB. */
									*td=lookup32[b] | 0xFF000000;
								++td;
							}
							s += extra_source_stride;
							td += extra_buffer_stride;
						}
					}
					break;
				case 4: // 32-bit blend
					{
						int extra_buffer_stride = (buffer_stride >> 2) - sx;
						__u32 *td = (__u32 *)d;
						for (int ay = 0; ay < sy; ay++)
						{
							int ax;
							for (ax = 0; ax < sx; ax++)
							{
								int b = (*s++) >> 4;
								if (b)
								{
									unsigned char frame_a = (*td) >> 24 & 0xFF;
									unsigned char frame_r = (*td) >> 16 & 0xFF;
									unsigned char frame_g = (*td) >> 8 & 0xFF;
									unsigned char frame_b = (*td) & 0xFF;

									unsigned char da = lookup32[b] >> 24 & 0xFF;
									unsigned char dr = lookup32[b] >> 16 & 0xFF;
									unsigned char dg = lookup32[b] >> 8 & 0xFF;
									unsigned char db = lookup32[b] & 0xFF;

#define BLEND(y, x, a) (y + (((x-y) * a)>>8))
									/* blend the output alpha the same way the color channels are blended,
									   from whatever is already at the destination towards the glyph's own
									   ink alpha -- otherwise a fully-opaque foreground color (alpha 0, see
									   gRGB) turns into a fully-transparent stored alpha (0xFF) at every
									   pixel the glyph touches, making the text vanish against anything that
									   composites using that alpha channel (e.g. an alpha-blended layer
									   painted on top of another one). */
									frame_a = BLEND(frame_a, (unsigned char)(currentforeground.a ^ 0xFF), da) & 0xFF;
									frame_r = BLEND(frame_r, dr, da) & 0xFF;
									frame_g = BLEND(frame_g, dg, da) & 0xFF;
									frame_b = BLEND(frame_b, db, da) & 0xFF;
#undef BLEND
									*td = (frame_a << 24) | (frame_r << 16) | (frame_g << 8) | frame_b;
								}
								++td;
							}
							s += extra_source_stride;
							td += extra_buffer_stride;
						}
					}
					break;
				}
			}
		}

		/* Free the temporary grayscale bitmap fetched above for this inverted
		 * glyph, now that the rasterizer has fully consumed it. Safe to call
		 * with NULL. */
		if (inv_local)
			FT_Done_Glyph(inv_local);
	}
}

void eTextPara::realign(int dir)	// der code hier ist ein wenig merkwuerdig.
{
	glyphString::iterator begin(glyphs.begin()), c(glyphs.begin()), end(glyphs.begin()), last;
	std::list<int>::const_iterator line_dir(lineDirections.begin());
	if (dir == dirLeft)
		return;
	while (c != glyphs.end())
	{
		bool line_rtl = line_dir != lineDirections.end() && *line_dir++ != 0;
		int linelength=0;
		int numspaces=0, num=0;
		begin=end;

		ASSERT( end != glyphs.end());

			// zeilenende suchen
		do {
			last=end;
			++end;
		} while ((end != glyphs.end()) && (!(end->flags&GS_ISFIRST)));
			// end zeigt jetzt auf begin der naechsten zeile

		for (c=begin; c!=end; ++c)
		{
				// space am zeilenende skippen
			if ((c==last) && (c->flags&GS_ISSPACE))
				continue;

			if (c->flags&GS_ISSPACE)
				numspaces++;
			linelength+=c->w;
			num++;
		}

		switch (dir)
		{
		case dirCenterIfFits:
			// If the text is larger than the available space,
			// don't re-align but align left.
			if (linelength > area.width())
				return;
			dir = dirCenter;
			[[fallthrough]];
		case dirRight:
		case dirCenter:
		case dirBidi:
		{
			int offset = (dir == dirBidi) ?
				(line_rtl ? area.width() - linelength : 0) :
				area.width() - linelength;
			if (dir == dirCenter)
				offset /= 2;
			while (begin != end)
			{
				begin->bbox.moveBy(offset,0);
				begin->x += offset;
				++begin;
			}
			break;
		}
		case dirBlock:
		{
			if (end == glyphs.end())
			{
				/* last line, use left alignment */
				continue;
			}

			if (!numspaces)
			{
				/* no spaces, use left alignment */
				continue;
			}

			if (last->flags & GS_LF)
			{
				/* line ends with a linefeed, use left alignment */
				continue;
			}

			int off=(area.width()-linelength)*256/(numspaces?numspaces:(num-1));
			int curoff=0;
			while (begin != end)
			{
				int doadd=0;
				if (begin->flags & GS_ISSPACE)
					doadd=1;
				begin->x+=curoff>>8;
				begin->bbox.moveBy(curoff>>8,0);
				if (doadd)
					curoff+=off;
				++begin;
			}
			break;
		}
		}
	}
	bboxValid=false;
	calc_bbox();
}

void eTextPara::clear()
{
	singleLock s(ftlock);

	current_font = 0;
	replacement_font = 0;
	fallback_font = 0;
	arabic_font = 0;
	current_face = replacement_face = fallback_face = arabic_face = 0;

	for (unsigned int i = 0; i < glyphs.size(); i++)
	{
		if (glyphs[i].image) FT_Done_Glyph(glyphs[i].image);
		if (glyphs[i].borderimage) FT_Done_Glyph(glyphs[i].borderimage);
	}
	glyphs.clear();
	lineOffsets.clear();
	lineChars.clear();
	lineDirections.clear();
	charCount = 0;
	currentLineRtl = false;
	doTopBottomReordering = false;
	bboxValid = 0;
	totalheight = 0;
}

eAutoInitP0<fontRenderClass> init_fontRenderClass(eAutoInitNumbers::graphic-1, "Font Render Class");
