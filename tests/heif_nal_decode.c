/*
 * Decode a buffer of 4-byte big-endian length-prefixed HEVC NAL units.
 *
 * This is the call sequence libheif 1.10.0 uses for an hvc1 image on a
 * non-Emscripten build: de265_new_decoder, one worker thread, de265_push_NAL
 * for each length-prefixed NAL (libde265_v1_push_data), de265_flush_data,
 * then de265_decode (libde265_v1_decode_image).
 *
 * A fatal signal means the installed libde265 overflowed while decoding.
 * A normal exit, including a libde265 error return, means it did not.
 */
#include <libde265/de265.h>

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

int main(int argc, char** argv) {
  FILE* f;
  long n;
  uint8_t* buf;
  size_t ptr;
  int nals;
  int more;
  de265_decoder_context* ctx;
  de265_error err;

  if (argc != 2) {
    fprintf(stderr, "usage: %s <length-prefixed-hevc>\n", argv[0]);
    return 2;
  }

  f = fopen(argv[1], "rb");
  if (!f) {
    perror(argv[1]);
    return 2;
  }
  if (fseek(f, 0, SEEK_END) != 0) {
    return 2;
  }
  n = ftell(f);
  if (n < 0) {
    return 2;
  }
  if (fseek(f, 0, SEEK_SET) != 0) {
    return 2;
  }
  buf = malloc((size_t) n);
  if (!buf) {
    return 2;
  }
  if (fread(buf, 1, (size_t) n, f) != (size_t) n) {
    return 2;
  }
  fclose(f);

  fprintf(stderr, "version %s bytes %ld\n", de265_get_version(), n);
  de265_init();
  ctx = de265_new_decoder();
  if (!ctx) {
    fprintf(stderr, "de265_new_decoder failed\n");
    return 2;
  }
  de265_start_worker_threads(ctx, 1);

  ptr = 0;
  nals = 0;
  while (ptr < (size_t) n) {
    uint32_t nal_size;
    if ((size_t) n - ptr < 4) {
      fprintf(stderr, "truncated nal length\n");
      return 2;
    }
    nal_size = ((uint32_t) buf[ptr] << 24) | ((uint32_t) buf[ptr + 1] << 16) |
               ((uint32_t) buf[ptr + 2] << 8) | (uint32_t) buf[ptr + 3];
    ptr += 4;
    if (nal_size > (size_t) n - ptr) {
      fprintf(stderr, "nal exceeds buffer\n");
      return 2;
    }
    de265_push_NAL(ctx, buf + ptr, (int) nal_size, 0, NULL);
    ptr += nal_size;
    nals++;
  }
  fprintf(stderr, "pushed %d nals\n", nals);

  de265_flush_data(ctx);
  more = 1;
  while (more) {
    const struct de265_image* img;
    more = 0;
    err = de265_decode(ctx, &more);
    if (err != DE265_OK) {
      fprintf(stderr, "decode err %s\n", de265_get_error_text(err));
      break;
    }
    img = de265_get_next_picture(ctx);
    if (img) {
      fprintf(stderr, "picture %dx%d\n", de265_get_image_width(img, 0),
              de265_get_image_height(img, 0));
      de265_release_next_picture(ctx);
    }
  }

  de265_free_decoder(ctx);
  de265_free();
  free(buf);
  fprintf(stderr, "clean exit\n");
  return 0;
}
